# BankOps AI

[![tests](https://github.com/shreyagilda/bankops.ai/actions/workflows/tests.yml/badge.svg)](https://github.com/shreyagilda/bankops.ai/actions)

An incident investigation workspace for banking technology teams. It detects anomalies in service metrics, retrieves matching runbook guidance, drafts a root-cause hypothesis with a **local** language model, and proposes a fix that a human must approve before anything happens.

**Live demo (runs in the browser, no sign-in):** https://huggingface.co/spaces/shreyagilda/bankops-ai

No paid APIs or keys. The model runs locally through [Ollama](https://ollama.com), and the project works without it.

## How it works

```
 incident metrics + logs
        |
        v
 anomaly detection (median/MAD baseline)      runbooks (data/runbooks)
        |                                            |
        +----------------> RAG retrieval <-----------+
                         (TF-IDF cosine)
                               |
                               v
                local LLM via Ollama  --(unavailable)-->  rule-based fallback
                               |
                               v
                  proposed action  (status: pending)
                               |
                    human approver decides
                               v
                   approved / rejected + audit log (SQLite)
```

- **Anomaly detection:** each metric is scored against its pre-incident baseline with a robust modified z-score. A plain median fails when an incident covers half the window, so the baseline is fixed to the leading points.
- **RAG:** pure-Python TF-IDF retrieval over runbook paragraphs. No embedding service needed.
- **Human approval:** analysts investigate, approvers decide, and nobody can decide a proposal they requested (separation of duties). Every step is written to an audit log.
- **Sample data:** four synthetic banking incidents (card authorization timeouts, ACH batch delay, mobile login failures, wire velocity spike). One metric is deliberately clean to show the detector doesn't flag everything.

## Run it

```
pip install -r requirements.txt
uvicorn app.main:app          # http://localhost:8000
python -m pytest -q           # 12 tests
```

Optional local model: install Ollama, run `ollama pull llama3.2`, and keep it running. Without it, analysis uses the rule-based fallback and the UI says which engine produced the text.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/incidents` | Incidents with detected anomalies |
| `POST /api/incidents/{id}/investigate` | Run retrieval, detection and analysis; creates a pending proposal |
| `GET /api/approvals` | List proposals |
| `POST /api/approvals/{id}/decision` | Approve or reject (approver role) |
| `GET /api/audit` | Audit log |

Interactive docs at `/docs` when the server is running.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BANKOPS_AUTH` | `demo` | `demo` is open with a role switch; `on` requires API tokens |
| `BANKOPS_USERS` | demo tokens | `name:token:role,...` with role `analyst` or `approver` |
| `BANKOPS_DB` | `data/bankops.db` | SQLite path |
| `OLLAMA_URL` / `OLLAMA_MODEL` | `localhost:11434` / `llama3.2` | Local model endpoint |

Add your own runbooks as `.md` files in `data/runbooks` (blank line between paragraphs, fix steps start with `ACTION:`).

## Repository layout

```
app/        FastAPI backend and engine (anomalies, RAG, LLM, workflow)
data/       sample incidents and runbooks
static/     dashboard served by the backend
demo/       standalone browser-only version (same UI, in-browser engine)
tests/      pytest suite
Dockerfile  container image (works on any container host)
```

## Limitations

- Incidents and runbooks are synthetic. Do not point demo mode at production systems.
- Token sign-in (`BANKOPS_AUTH=on`) is a simple shared-secret scheme. A real deployment needs single sign-on and HTTPS.
- Analysis quality depends on the local model you choose. The rule-based fallback is a template, not reasoning.
- The browser demo in `demo/` has no LLM and keeps data in memory only.

## License

MIT
