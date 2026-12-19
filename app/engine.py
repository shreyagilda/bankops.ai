"""BankOps AI engine: anomaly detection, RAG retrieval, local LLM, approval workflow."""
import json, math, os, re, statistics, uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import httpx

DATA = Path(__file__).resolve().parent.parent / "data"

def load_incidents():
    return json.loads((DATA / "incidents.json").read_text())

def detect_anomalies(series, threshold=3.5):
    """Flag points that deviate from the pre-incident baseline (first half of the window)
    using a robust modified z-score (median/MAD). A plain median breaks when the incident
    covers half the window, so the baseline is fixed to the leading points."""
    if len(series) < 6:
        return []
    base = series[:max(5, len(series) // 2)]
    med = statistics.median(base)
    mad = statistics.median(abs(x - med) for x in base)
    if mad:
        z = lambda x: 0.6745 * (x - med) / mad
    else:
        mean_ad = statistics.mean(abs(x - med) for x in base)
        if not mean_ad:
            return [i for i, x in enumerate(series) if x != med]
        z = lambda x: (x - med) / (1.253314 * mean_ad)
    return [i for i, x in enumerate(series) if abs(z(x)) > threshold]

def tok(text):
    return re.findall(r"[a-z0-9]+", text.lower())

class Index:
    """TF-IDF cosine retrieval over runbook paragraphs."""
    def __init__(self):
        self.docs = []
        for p in sorted((DATA / "runbooks").glob("*.md")):
            for chunk in re.split(r"\n\s*\n", p.read_text()):
                if chunk.strip():
                    self.docs.append((p.stem, chunk.strip()))
        self.tf = [Counter(tok(t)) for _, t in self.docs]
        df = Counter(w for c in self.tf for w in c)
        n = len(self.docs)
        self.idf = {w: math.log((1 + n) / (1 + d)) + 1 for w, d in df.items()}
        self.norm = [self._n(c) for c in self.tf]

    def _n(self, c):
        return math.sqrt(sum((v * self.idf.get(w, 1)) ** 2 for w, v in c.items())) or 1

    def search(self, query, k=3):
        q = Counter(tok(query)); qn = self._n(q); out = []
        for i, c in enumerate(self.tf):
            s = sum(q[w] * c[w] * self.idf[w] ** 2 for w in q if w in c) / (qn * self.norm[i])
            if s > 0:
                out.append({"source": self.docs[i][0], "text": self.docs[i][1], "score": round(s, 3)})
        return sorted(out, key=lambda d: -d["score"])[:k]

INDEX = Index()

def ask_llm(prompt):
    """Local model via Ollama (no API key). Returns (text, mode); text is None if unavailable."""
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
    model = os.environ.get("OLLAMA_MODEL", "llama3.2")
    try:
        r = httpx.post(f"{url}/api/generate", json={"model": model, "prompt": prompt, "stream": False}, timeout=90)
        r.raise_for_status()
        return r.json()["response"].strip(), f"ollama:{model}"
    except Exception:
        return None, "rules-fallback"

def with_anomalies(inc):
    return {**inc, "anomalies": {m: detect_anomalies(s) for m, s in inc["metrics"].items()}}

import sqlite3
from contextlib import closing

def _db():
    c = sqlite3.connect(os.environ.get("BANKOPS_DB", str(DATA / "bankops.db")))
    c.execute("CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, data TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS audit(n INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT)")
    return c

def _run(sql, args=()):
    with closing(_db()) as c, c:
        return c.execute(sql, args).fetchall()

def reset():
    _run("DELETE FROM proposals"); _run("DELETE FROM audit")

def log(actor, event, ref):
    _run("INSERT INTO audit(data) VALUES (?)", (json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                          "actor": actor, "event": event, "ref": ref}),))

def _save(p):
    _run("INSERT OR REPLACE INTO proposals(id, data) VALUES (?, ?)", (p["id"], json.dumps(p)))

def get_proposal(pid):
    r = _run("SELECT data FROM proposals WHERE id=?", (pid,))
    return json.loads(r[0][0]) if r else None

def list_proposals():
    return [json.loads(r[0]) for r in _run("SELECT data FROM proposals ORDER BY rowid")]

def list_audit():
    return [json.loads(r[0]) for r in _run("SELECT data FROM audit ORDER BY n")]

def investigate(inc, user="bankops-ai"):
    inc = with_anomalies(inc)
    hit = {m: i for m, i in inc["anomalies"].items() if i}
    evidence = INDEX.search(f"{inc['title']} {inc['system']} {inc['summary']} {' '.join(inc['logs'])}")
    action = next((l[7:].strip() for e in evidence for l in e["text"].splitlines() if l.startswith("ACTION:")),
                  "Escalate to the on-call engineer for manual triage.")
    sources = ", ".join(sorted({e["source"] for e in evidence})) or "none"
    prompt = (f"You are a banking incident analyst. Incident: {inc['title']} on {inc['system']} ({inc['severity']}).\n"
              f"Summary: {inc['summary']}\nLogs: {inc['logs']}\nAnomalous metrics: {list(hit)}\n"
              f"Runbook evidence: {[e['text'] for e in evidence]}\n"
              "Give a short likely root cause and next steps in under 120 words. Recommend only; a human approves any action.")
    text, mode = ask_llm(prompt)
    if text is None:
        text = (f"{inc['title']} on {inc['system']}: {len(hit)} metric(s) show statistical anomalies "
                f"({', '.join(hit) or 'none'}). Logs and runbook guidance ({sources}) point to a change-related cause. "
                f"Recommended next step: {action}")
    p = {"id": f"PRP-{uuid.uuid4().hex[:6]}", "incident_id": inc["id"], "analysis": text, "mode": mode,
         "evidence": evidence, "anomalous_metrics": list(hit), "action": action, "status": "pending",
         "created_by": user, "reviewer": None, "note": "", "decided_at": None}
    _save(p); log(user, "proposal created", p["id"])
    return p

def decide(pid, decision, reviewer, note=""):
    p = get_proposal(pid)
    if not p:
        raise KeyError(pid)
    if p["status"] != "pending":
        raise ValueError("already decided")
    if reviewer == p["created_by"]:
        raise PermissionError("separation of duties: you cannot decide a proposal you requested")
    p.update(status="approved" if decision == "approve" else "rejected", reviewer=reviewer, note=note,
             decided_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    _save(p); log(reviewer, p["status"], pid)
    return p
