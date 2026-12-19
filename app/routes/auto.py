"""API de l'autonomie : règles, simulation, décisions, présence, habitudes, Telegram."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..auth import AuthError, Principal
from ..auto import engine, habits, i18n, presence
from ..devices import registry

router = APIRouter(prefix="/api/auto")


def eng(request: Request) -> engine.Engine:
    return request.app.state.engine


def tg(request: Request):
    return request.app.state.telegram


def _rule_view(r, lang):
    return {**r, "summary": None}


# ------------------------------------------------------------------ règles
@router.get("/rules")
def rules_list(p: Principal = Depends(auth.admin)):
    return {"rules": engine.all_rules(), "triggers": list(engine.EVENT_TRIGGERS) + ["schedule"],
            "device_triggers": sorted(engine.DEVICE_TRIGGERS), "conditions": list(engine.CONDITIONS),
            "actions": list(engine.ACTIONS), "autonomy": list(engine.AUTONOMY)}


class RuleIn(BaseModel):
    name: str = Field(max_length=80)
    enabled: bool = True
    trigger: dict
    conditions: list[dict] = []
    actions: list[dict] = []
    autonomy: str = "notify"
    recipients: str = "admins"
    cooldown: int = 600


def _save(rid, body, p, request):
    try:
        r = engine.save(rid, body.model_dump(), p.name)
    except ValueError as e:
        raise AuthError(400, str(e))
    events.audit(p.name, p.via, "rule.save", r["name"], {"autonomy": r["autonomy"], "enabled": r["enabled"]}, ip=auth.client_ip(request))
    return r


@router.post("/rules")
def rule_create(body: RuleIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    return _save(None, body, p, request)


@router.put("/rules/{rid}")
def rule_update(rid: str, body: RuleIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    if not engine.get(rid):
        raise AuthError(404, "not_found")
    return _save(rid, body, p, request)


class RulePatch(BaseModel):
    enabled: bool | None = None
    autonomy: str | None = None


@router.patch("/rules/{rid}")
def rule_patch(rid: str, body: RulePatch, request: Request, p: Principal = Depends(auth.sudo_admin)):
    if not engine.get(rid):
        raise AuthError(404, "not_found")
    try:
        r = engine.patch(rid, body.enabled, body.autonomy)
    except ValueError as e:
        raise AuthError(400, str(e))
    events.audit(p.name, p.via, "rule.patch", r["name"], body.model_dump(exclude_none=True), ip=auth.client_ip(request))
    return r


@router.delete("/rules/{rid}")
def rule_delete(rid: str, request: Request, p: Principal = Depends(auth.sudo_admin)):
    r = engine.get(rid)
    engine.delete(rid)
    events.audit(p.name, p.via, "rule.delete", (r or {}).get("name"), ip=auth.client_ip(request))
    return {"ok": True}


class SimIn(BaseModel):
    rule: RuleIn
    days: int = Field(7, ge=1, le=60)


@router.post("/simulate")
def simulate(body: SimIn, request: Request, p: Principal = Depends(auth.admin)):
    b = body.rule.model_dump()
    try:
        trig, conds, acts, cd = engine.validate(b["trigger"], b["conditions"], b["actions"] or [{"kind": "notify"}],
                                                b["autonomy"], b["recipients"], b["cooldown"])
    except ValueError as e:
        raise AuthError(400, str(e))
    rule = {"trigger": trig, "conditions": conds, "actions": acts, "cooldown": cd}
    hits = eng(request).simulate(rule, body.days)
    lang = p.user["lang"]
    return {"days": body.days, "count": len(hits),
            "hits": [{"ts": h["ts"], "device": h.get("device"),
                      "text": i18n.event_text(h, lang) if h["type"] != "schedule" else i18n.t("auto.trig.schedule_at", lang, time=trig["time"])}
                     for h in hits[-200:][::-1]],
            "actions": [engine.action_text(a, {"data": {"name": "…"}}, lang) for a in acts if a["kind"] != "notify"]}


# ------------------------------------------------------------------ décisions
def _decision_view(d, lang):
    what, acts = engine.describe(d, lang)
    return {"id": d["id"], "ts": d["ts"], "rule_id": d["rule_id"], "rule": d["rule_name"], "status": d["status"],
            "autonomy": d["autonomy"], "what": what, "actions": acts, "device": d["context"].get("device"),
            "results": d["results"], "can_undo": bool(d["undo"]) and d["status"] in ("done", "partial") and (d["expires"] or 0) > db.now(),
            "expires": d["expires"], "decided_by": d["decided_by"], "decided_at": d["decided_at"]}


@router.get("/decisions")
def decisions_list(status: str | None = None, p: Principal = Depends(auth.admin)):
    st = tuple(s for s in (status or "").split(",") if s) or None
    return {"decisions": [_decision_view(d, p.user["lang"]) for d in engine.decisions(150, st)],
            "pending": len(engine.decisions(100, ("pending",)))}


class DecideIn(BaseModel):
    answer: str = Field(pattern="^(ok|no|undo)$")


@router.post("/decisions/{did}")
async def decide(did: int, body: DecideIn, request: Request, p: Principal = Depends(auth.admin)):
    if body.answer in ("ok", "undo"):
        auth.sudo_admin(request)               # agir sur le réseau : ré-authentification
    try:
        d = await eng(request).decide(did, body.answer, p.name)
    except LookupError:
        raise AuthError(404, "not_found")
    except ValueError as e:
        raise AuthError(409, str(e))
    events.audit(p.name, p.via, "auto.decide", str(did), {"answer": body.answer}, ip=auth.client_ip(request))
    return _decision_view(d, p.user["lang"])


# ------------------------------------------------------------------ présence
@router.get("/presence")
def presence_get(p: Principal = Depends(auth.member)):
    st = presence.state()
    for x in st["persons"]:
        x["devices"] = [{"mac": m, "name": registry.display_name(d), "active": bool(d["active"])}
                        for m in x["macs"] if (d := registry.get(m))]
        if not p.is_admin:
            x.pop("macs", None)
    st["away_minutes"] = presence.away_after() // 60
    return st


class AwayIn(BaseModel):
    minutes: int = Field(ge=presence.AWAY_MIN, le=presence.AWAY_MAX)


@router.put("/presence/settings")
def presence_settings(body: AwayIn, request: Request, p: Principal = Depends(auth.admin)):
    db.set_setting("presence_away_minutes", body.minutes)
    events.audit(p.name, p.via, "presence.settings", None, {"away_minutes": body.minutes}, ip=auth.client_ip(request))
    presence.evaluate()
    return {"away_minutes": body.minutes}


class PersonIn(BaseModel):
    name: str = Field(max_length=40)
    macs: list[str] = []
    user_id: int | None = None


@router.post("/persons")
def person_create(body: PersonIn, request: Request, p: Principal = Depends(auth.admin)):
    try:
        r = presence.save(None, body.name, body.macs, body.user_id)
    except ValueError as e:
        raise AuthError(400, str(e))
    presence.evaluate(announce=False)
    events.audit(p.name, p.via, "person.save", r["name"], ip=auth.client_ip(request))
    return presence.get(r["id"])


@router.put("/persons/{pid}")
def person_update(pid: str, body: PersonIn, request: Request, p: Principal = Depends(auth.admin)):
    if not presence.get(pid):
        raise AuthError(404, "not_found")
    try:
        r = presence.save(pid, body.name, body.macs, body.user_id)
    except ValueError as e:
        raise AuthError(400, str(e))
    presence.evaluate(announce=False)
    events.audit(p.name, p.via, "person.save", r["name"], ip=auth.client_ip(request))
    return presence.get(pid)


@router.delete("/persons/{pid}")
def person_delete(pid: str, request: Request, p: Principal = Depends(auth.admin)):
    r = presence.get(pid)
    presence.delete(pid)
    events.audit(p.name, p.via, "person.delete", (r or {}).get("name"), ip=auth.client_ip(request))
    return {"ok": True}


@router.get("/presence/history")
def presence_history(days: int = 7, start: int | None = None, end: int | None = None, p: Principal = Depends(auth.member)):
    """Changements de présence sur une fenêtre (au plus 31 jours en arrière), avec l'état de chacun juste avant."""
    now = db.now()
    floor = now - 31 * 86400
    end = min(int(end or now), now)
    start = max(int(start if start is not None else now - min(days, 30) * 86400), floor)
    if start >= end:
        raise AuthError(400, "invalid_value", field="start")
    rows = db.q("SELECT person, ts, home FROM presence_log WHERE ts>=? AND ts<=? ORDER BY ts", (start, end))
    before = {r["person"]: bool(r["home"]) for r in db.q(
        "SELECT l.person, l.home FROM presence_log l JOIN (SELECT person, MAX(ts) AS ts FROM presence_log WHERE ts<? GROUP BY person) m "
        "ON m.person=l.person AND m.ts=l.ts", (start,))}
    return {"log": rows, "before": before, "start": start, "end": end, "floor": floor}


# ------------------------------------------------------------------ habitudes
@router.get("/habits/{mac}")
def habits_get(mac: str, p: Principal = Depends(auth.member)):
    d = registry.get(mac.lower())
    if not d or (d.get("hidden") and not p.is_admin):
        raise AuthError(404, "not_found")
    return habits.profile(d["mac"])


# ------------------------------------------------------------------ Telegram
@router.get("/telegram")
def telegram_get(request: Request, p: Principal = Depends(auth.member)):
    me = db.one("SELECT tg_name, level, linked FROM telegram_chats WHERE user_id=?", (p.user["id"],))
    from ..auto.telegram import assistant_enabled
    out = {"configured": bool(tg(request).token()), "bot": db.get_setting("telegram_bot"), "me": me, "assistant": assistant_enabled()}
    if p.is_admin:
        out["state"] = tg(request).state
        out["linked"] = db.q("SELECT u.username, u.role, t.tg_name, t.level, t.linked FROM telegram_chats t JOIN users u ON u.id=t.user_id ORDER BY u.username")
    return out


class TokenIn(BaseModel):
    token: str = Field("", max_length=100)


@router.put("/telegram/config")
async def telegram_config(body: TokenIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    try:
        st = await tg(request).configure(body.token)
    except RuntimeError as e:
        raise AuthError(400, "telegram_token_refused", message=str(e))
    events.audit(p.name, p.via, "telegram.config", db.get_setting("telegram_bot") if body.token else None, ip=auth.client_ip(request))
    return {"ok": True, "state": st, "bot": db.get_setting("telegram_bot") if body.token else None}


class TgAssistantIn(BaseModel):
    enabled: bool


@router.put("/telegram/assistant")
def telegram_assistant(body: TgAssistantIn, request: Request, p: Principal = Depends(auth.admin)):
    db.set_setting("telegram_assistant", {"enabled": body.enabled})
    events.audit(p.name, p.via, "telegram.assistant", None, {"enabled": body.enabled}, ip=auth.client_ip(request))
    return {"enabled": body.enabled}


@router.post("/telegram/link")
def telegram_link(request: Request, p: Principal = Depends(auth.member)):
    if not tg(request).token():
        raise AuthError(409, "telegram_not_configured")
    code = tg(request).new_code(p.user["id"])
    bot = db.get_setting("telegram_bot")
    return {"code": code, "url": f"https://t.me/{bot}?start={code}" if bot else None, "bot": bot, "ttl": 900}


class LevelIn(BaseModel):
    level: str = Field(pattern="^(all|important|off)$")


@router.put("/telegram/me")
def telegram_level(body: LevelIn, p: Principal = Depends(auth.member)):
    db.run("UPDATE telegram_chats SET level=? WHERE user_id=?", (body.level, p.user["id"]))
    return {"ok": True, "level": body.level}


@router.delete("/telegram/me")
def telegram_unlink(request: Request, p: Principal = Depends(auth.member)):
    db.run("DELETE FROM telegram_chats WHERE user_id=?", (p.user["id"],))
    events.audit(p.name, p.via, "telegram.unlink", None, ip=auth.client_ip(request))
    return {"ok": True}


@router.post("/telegram/test")
async def telegram_test(request: Request, p: Principal = Depends(auth.member)):
    me = db.one("SELECT chat_id FROM telegram_chats WHERE user_id=?", (p.user["id"],))
    if not me:
        raise AuthError(409, "telegram_not_linked")
    m = await tg(request).send(me["chat_id"], i18n.t("tg.test", p.user["lang"]))
    if not m:
        raise AuthError(502, "telegram_send_failed")
    return {"ok": True}
