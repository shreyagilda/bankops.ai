import pytest
from fastapi.testclient import TestClient
from app import engine as E
from app.main import app

A = {"X-API-Token": "analyst-demo-token"}
P = {"X-API-Token": "approver-demo-token"}
client = TestClient(app)

@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setenv("BANKOPS_AUTH", "on")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")  # force offline fallback
    monkeypatch.setenv("BANKOPS_DB", str(tmp_path / "t.db"))
    E.reset()

def propose(iid, headers=A):
    return client.post(f"/api/incidents/{iid}/investigate", headers=headers).json()

def test_detects_spike():
    assert E.detect_anomalies([1, 1.1, 0.9, 1, 1.05, 30, 1, 1]) == [5]

def test_flat_series_has_no_anomalies():
    assert E.detect_anomalies([5, 5, 5, 5, 5, 5]) == []

def test_sustained_incident_is_detected():
    assert E.detect_anomalies([200, 210, 205, 215, 208, 212, 1900, 3400, 3600, 3300, 3100, 3200])[:3] == [6, 7, 8]

def test_rag_retrieves_right_runbook():
    assert E.INDEX.search("card authorization timeout issuer")[0]["source"] == "card-switch"

def test_auth_required():
    assert client.get("/api/incidents").status_code == 401
    assert client.get("/api/incidents", headers={"X-API-Token": "wrong"}).status_code == 401
    assert client.get("/api/me", headers=P).json() == {"name": "approver", "role": "approver"}

def test_incidents_listed_with_anomalies():
    data = client.get("/api/incidents", headers=A).json()
    assert len(data) == 4 and data[0]["anomalies"]["latency_ms"]

def test_investigation_creates_pending_proposal():
    p = propose("INC-2041")
    assert p["status"] == "pending" and "roll back" in p["action"].lower()
    assert p["mode"] == "rules-fallback" and p["created_by"] == "analyst"

def test_analyst_cannot_decide():
    pid = propose("INC-2041")["id"]
    assert client.post(f"/api/approvals/{pid}/decision", headers=A, json={"decision": "approve"}).status_code == 403

def test_separation_of_duties():
    pid = propose("INC-2041", P)["id"]
    r = client.post(f"/api/approvals/{pid}/decision", headers=P, json={"decision": "approve"})
    assert r.status_code == 403

def test_approval_flow_persistence_and_audit():
    pid = propose("INC-2044")["id"]
    r = client.post(f"/api/approvals/{pid}/decision", headers=P, json={"decision": "approve", "note": "ok"})
    assert r.json()["status"] == "approved" and r.json()["reviewer"] == "approver"
    assert client.post(f"/api/approvals/{pid}/decision", headers=P, json={"decision": "reject"}).status_code == 409
    assert E.get_proposal(pid)["status"] == "approved"  # read back from SQLite
    log = client.get("/api/audit", headers=A).json()
    assert [(a["actor"], a["event"]) for a in log] == [("analyst", "proposal created"), ("approver", "approved")]

def test_validation_and_not_found():
    assert client.get("/api/incidents/NOPE", headers=A).status_code == 404
    pid = propose("INC-2042")["id"]
    assert client.post(f"/api/approvals/{pid}/decision", headers=P, json={"decision": "maybe"}).status_code == 422
    assert client.post("/api/approvals/PRP-none/decision", headers=P, json={"decision": "approve"}).status_code == 404

def test_demo_mode_needs_no_sign_in(monkeypatch):
    monkeypatch.setenv("BANKOPS_AUTH", "demo")
    assert client.get("/api/config").json() == {"auth": "demo"}
    assert client.get("/api/incidents").status_code == 200
    pid = client.post("/api/incidents/INC-2041/investigate").json()["id"]
    assert client.post(f"/api/approvals/{pid}/decision", json={"decision": "approve"}).status_code == 403  # analyst role
    r = client.post(f"/api/approvals/{pid}/decision", headers={"X-Demo-Role": "approver"}, json={"decision": "approve"})
    assert r.json()["status"] == "approved"
