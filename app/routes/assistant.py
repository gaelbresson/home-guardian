"""API de l'assistant : conversations, réglages, consommation, rapports ; point d'entrée MCP."""

import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import auth, db, events, security
from ..assistant import budget, claude, mcp, report
from ..auth import AuthError, Principal

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ MCP (jeton d'API obligatoire)
@router.post("/mcp")
async def mcp_endpoint(request: Request):
    p = auth.resolve(request)
    if not p or p.session is not None:
        return JSONResponse({"error": "bearer token required"}, status_code=401,
                            headers={"WWW-Authenticate": 'Bearer realm="home-guardian"'})
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, status_code=400)
    if isinstance(body, list):
        out = [r for r in [await mcp.handle(request.app, p, m) for m in body[:20]] if r]
        return JSONResponse(out) if out else Response(status_code=202)
    r = await mcp.handle(request.app, p, body)
    return JSONResponse(r) if r else Response(status_code=202)


@router.get("/mcp")
async def mcp_get():
    return JSONResponse({"error": "use POST (streamable HTTP, JSON responses)"}, status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete():
    return Response(status_code=204)


# ------------------------------------------------------------------ état et réglages
def _state(p):
    st = budget.settings()
    out = {"configured": claude.configured(), "has_token": bool(claude.token()), "cli": bool(claude.binary()),
           "budget": budget.status(), "model": st["model"]}
    if p.is_admin:
        out["settings"] = {k: st[k] for k in ("limit", "capacity_usd", "model", "max_turns", "report")}
    return out


@router.get("/assistant")
def assistant_state(p: Principal = Depends(auth.member)):
    chats = db.q("SELECT id, title, updated FROM ai_chats WHERE user_id=? ORDER BY updated DESC LIMIT 30", (p.user["id"],))
    return {**_state(p), "chats": chats}


class ConfigIn(BaseModel):
    token: str | None = Field(None, max_length=400)
    model: str | None = Field(None, pattern="^(haiku|sonnet|opus|fable)$")
    limit: float | None = Field(None, ge=1, le=50)
    capacity_usd: float | None = Field(None, ge=0.5, le=500)
    max_turns: int | None = Field(None, ge=1, le=20)
    report: dict | None = None


@router.put("/assistant/config")
async def assistant_config(body: ConfigIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    s = db.get_setting("assistant") or {}
    for k in ("model", "limit", "capacity_usd", "max_turns"):
        if getattr(body, k) is not None:
            s[k] = getattr(body, k)
    if body.report is not None:
        r = body.report
        s["report"] = {"enabled": bool(r.get("enabled", True)), "weekday": max(0, min(6, int(r.get("weekday", 0)))),
                       "hour": max(0, min(23, int(r.get("hour", 8)))), "recipients": "all" if r.get("recipients") == "all" else "admins"}
    db.set_setting("assistant", s)
    test = None
    if body.token is not None:
        tok = body.token.strip()
        if not tok:
            security.set_secret("claude_oauth_token", None)
        else:
            if not tok.startswith("sk-ant-"):
                raise AuthError(400, "ai_token_invalid")
            try:
                r = await claude.check_token(tok)
            except claude.Refused as e:
                r = {"status": "error", "error": e.detail["code"], "text": ""}
            if r["status"] != "ok":
                security.set_secret("claude_oauth_token", None)
                raise AuthError(400, "ai_token_refused", message=str(r.get("error") or r.get("text"))[:200])
            test = {"text": r["text"][:200], "share": r.get("share"), "measured": r.get("measured")}
    events.audit(p.name, p.via, "assistant.config", None, {k: v for k, v in body.model_dump(exclude_none=True).items() if k != "token"} |
                 ({"token": "set" if body.token else "removed"} if body.token is not None else {}), ip=auth.client_ip(request))
    return {**_state(p), "test": test}


@router.get("/assistant/usage")
def assistant_usage(hours: int = 168, p: Principal = Depends(auth.member)):
    return {"budget": budget.status(), "history": budget.history(max(1, min(hours, 720)))}


# ------------------------------------------------------------------ conversations
def _chat(cid, p):
    c = db.one("SELECT * FROM ai_chats WHERE id=? AND user_id=?", (cid, p.user["id"]))
    if not c:
        raise AuthError(404, "not_found")
    return c


@router.post("/assistant/chats")
def chat_new(p: Principal = Depends(auth.member)):
    cid = "c" + security.new_code(10).lower()
    db.run("INSERT INTO ai_chats(id, user_id, title, created, updated) VALUES(?,?,?,?,?)", (cid, p.user["id"], None, db.now(), db.now()))
    return {"id": cid}


@router.get("/assistant/chats/{cid}")
def chat_get(cid: str, p: Principal = Depends(auth.member)):
    c = _chat(cid, p)
    msgs = db.q("SELECT id, role, text, tools, share, ts FROM ai_messages WHERE chat_id=? ORDER BY id", (cid,))
    for m in msgs:
        m["tools"] = json.loads(m["tools"]) if m["tools"] else []
    return {"id": c["id"], "title": c["title"], "messages": msgs}


@router.delete("/assistant/chats/{cid}")
def chat_delete(cid: str, p: Principal = Depends(auth.member)):
    _chat(cid, p)
    db.run("DELETE FROM ai_chats WHERE id=?", (cid,))
    return {"ok": True}


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/assistant/chats/{cid}/ask")
async def chat_ask(cid: str, body: AskIn, request: Request, p: Principal = Depends(auth.member)):
    c = _chat(cid, p)
    db.run("INSERT INTO ai_messages(chat_id, role, text, ts) VALUES(?,?,?,?)", (cid, "user", body.text, db.now()))
    if not c["title"]:
        db.run("UPDATE ai_chats SET title=? WHERE id=?", (body.text.strip()[:60], cid))
    try:
        r = await claude.run(body.text, p.user, kind="chat", resume=c["session_id"])
    except claude.Refused as e:
        raise AuthError(429 if e.detail["code"].startswith("ai_budget") or e.detail["code"] == "ai_account_limit" else 409, **e.detail)
    if r["status"] != "ok" and not r["text"]:
        raise AuthError(502, "ai_failed", message=str(r.get("error"))[:200])
    text = r["text"] or "…"
    mid = db.run("INSERT INTO ai_messages(chat_id, role, text, tools, share, ts) VALUES(?,?,?,?,?,?)",
                 (cid, "assistant", text, json.dumps(r["tools"]), r["share"], db.now()))
    db.run("UPDATE ai_chats SET session_id=COALESCE(?, session_id), updated=? WHERE id=?", (r["session_id"], db.now(), cid))
    events.audit(p.name, p.via, "assistant.ask", cid, {"tools": r["tools"], "share": r["share"]}, ip=auth.client_ip(request))
    return {"message": {"id": mid, "role": "assistant", "text": text, "tools": r["tools"], "share": r["share"], "ts": db.now()},
            "budget": budget.status(), "measured": r["measured"]}


# ------------------------------------------------------------------ rapports
@router.get("/assistant/reports")
def reports_list(p: Principal = Depends(auth.member)):
    return {"reports": report.all_reports()}


class ReportIn(BaseModel):
    send: bool = False


@router.post("/assistant/reports")
async def reports_generate(body: ReportIn, request: Request, p: Principal = Depends(auth.admin)):
    rep = await report.generate(p.user["lang"])
    sent = await report.send(rep, request.app.state.telegram, budget.settings()["report"].get("recipients", "admins")) if body.send else 0
    events.audit(p.name, p.via, "assistant.report", str(rep["id"]), {"by_ai": rep["by_ai"], "sent": sent}, ip=auth.client_ip(request))
    return {"report": {"id": rep["id"], "ts": rep["ts"], "by_ai": rep["by_ai"], "text": rep["text"]}, "sent": sent}
