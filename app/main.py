import os, secrets
from pathlib import Path
from typing import Literal
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from . import engine as E

app = FastAPI(title="BankOps AI")
DEMO_USERS = "analyst:analyst-demo-token:analyst,approver:approver-demo-token:approver"

def users():
    """BANKOPS_USERS='name:token:role,...' with role analyst or approver. Defaults are demo-only."""
    raw = os.environ.get("BANKOPS_USERS", DEMO_USERS)
    return [dict(name=n, token=t, role=r) for n, t, r in (x.split(":") for x in raw.split(","))]

def auth(x_api_token: str = Header(default=""), x_demo_role: str = Header(default="analyst")):
    if os.environ.get("BANKOPS_AUTH", "demo") != "on":  # open demo mode: no sign-in, role picked in the UI
        role = x_demo_role if x_demo_role in ("analyst", "approver") else "analyst"
        return {"name": role, "role": role}
    for u in users():
        if secrets.compare_digest(u["token"], x_api_token):
            return u
    raise HTTPException(401, "missing or invalid API token")

class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = ""

def _inc(iid):
    for i in E.load_incidents():
        if i["id"] == iid:
            return i
    raise HTTPException(404, "incident not found")

@app.get("/api/health")
def health():
    return {"status": "ok"}

@app.get("/api/config")
def config():
    return {"auth": "on" if os.environ.get("BANKOPS_AUTH", "demo") == "on" else "demo"}

@app.get("/api/me")
def me(u=Depends(auth)):
    return {"name": u["name"], "role": u["role"]}

@app.get("/api/incidents")
def incidents(u=Depends(auth)):
    return [E.with_anomalies(i) for i in E.load_incidents()]

@app.get("/api/incidents/{iid}")
def incident(iid: str, u=Depends(auth)):
    return E.with_anomalies(_inc(iid))

@app.post("/api/incidents/{iid}/investigate")
def investigate(iid: str, u=Depends(auth)):
    return E.investigate(_inc(iid), u["name"])

@app.get("/api/approvals")
def approvals(u=Depends(auth)):
    return E.list_proposals()

@app.post("/api/approvals/{pid}/decision")
def decision(pid: str, d: Decision, u=Depends(auth)):
    if u["role"] != "approver":
        raise HTTPException(403, "only approvers can approve or reject actions")
    try:
        return E.decide(pid, d.decision, u["name"], d.note)
    except KeyError:
        raise HTTPException(404, "proposal not found")
    except ValueError:
        raise HTTPException(409, "proposal already decided")
    except PermissionError as e:
        raise HTTPException(403, str(e))

@app.get("/api/audit")
def audit(u=Depends(auth)):
    return E.list_audit()

@app.get("/")
def home():
    return FileResponse(Path(__file__).resolve().parent.parent / "static" / "index.html")
