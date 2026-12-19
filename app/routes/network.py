"""API réseau : bilan noté, corrections, planification, test Wi-Fi, trafic."""

import re

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..auth import AuthError, Principal
from ..devices import registry
from ..freebox.client import FreeboxError
from ..network import checkup as ck, fixes, traffic, wifitest
from ..network.checkup import ipv4_of, link_of

router = APIRouter(prefix="/api/network")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def _fb(request, need_settings=False):
    fb = request.app.state.freebox
    if fb.state != "connected":
        raise AuthError(503, "freebox_offline")
    if need_settings and not fb.permissions.get("settings"):
        raise AuthError(403, "freebox_no_settings_permission")
    return fb


def _mac(mac):
    mac = mac.lower()
    if not MAC_RE.match(mac):
        raise AuthError(400, "invalid_value", field="mac")
    return mac


# ------------------------------------------------------------------ bilan
@router.get("/checkup")
def checkup_latest(request: Request, id: int | None = None, p: Principal = Depends(auth.member)):
    c = request.app.state.checkup
    return {"checkup": ck.view(ck.get(id), p.user["lang"], p.is_admin), "state": c.state,
            "history": ck.history(), "schedule": ck.schedule() if p.is_admin else None,
            "night_upload_mb": int(db.get_setting("night_upload_mb", ck.NIGHT_UPLOAD_MB)) if p.is_admin else None}


@router.get("/checkup/state")
def checkup_state(request: Request, p: Principal = Depends(auth.member)):
    return request.app.state.checkup.state


@router.post("/checkup")
async def checkup_run(request: Request, p: Principal = Depends(auth.admin)):
    _fb(request)
    started = request.app.state.checkup.start("manual", p.name)
    if started:
        events.audit(p.name, p.via, "network.checkup", None, ip=auth.client_ip(request))
    return {"ok": True, "started": started, "state": request.app.state.checkup.state}


class FixIn(BaseModel):
    id: str = Field(max_length=80)


@router.post("/fix")
async def fix_apply(body: FixIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    last = ck.get()
    offered = {f.get("fix") for f in (last or {}).get("findings", []) if f.get("fix")}
    if body.id not in offered:
        raise AuthError(400, "fix_unknown")       # seule une correction proposée par le dernier bilan est permise
    try:
        fixes.calls(body.id)
    except ValueError:
        raise AuthError(400, "fix_invalid")     # proposée mais mal comprise : défaut de home-guardian
    fb = _fb(request, need_settings=True)
    try:
        await fixes.apply(fb, request.app.state.tuya, body.id)
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))
    events.audit(p.name, p.via, "network.fix", body.id, ip=auth.client_ip(request))
    events.publish("network.fix", {"id": body.id, "by": p.name}, "notice")
    return {"ok": True}


class ScheduleIn(BaseModel):
    enabled: bool
    hour: int = Field(ge=0, le=23)
    night_upload_mb: int = Field(300, ge=10, le=100000)


@router.put("/schedule")
def schedule_set(body: ScheduleIn, request: Request, p: Principal = Depends(auth.admin)):
    db.set_setting("checkup_schedule", {"enabled": body.enabled, "hour": body.hour})
    db.set_setting("night_upload_mb", body.night_upload_mb)
    events.audit(p.name, p.via, "network.schedule", None, body.model_dump(), ip=auth.client_ip(request))
    return {"ok": True, "schedule": ck.schedule(), "night_upload_mb": body.night_upload_mb}


# ------------------------------------------------------------------ Wi-Fi
@router.get("/wifi")
async def wifi_devices(request: Request, p: Principal = Depends(auth.member)):
    fb = _fb(request)
    try:
        hosts = await fb.get("/lan/browser/pub/") or []
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))
    out = []
    for h in hosts:
        lk = link_of(h)
        if not h.get("active") or lk["signal"] is None:
            continue
        mac = (h.get("l2ident") or {}).get("id", "").lower()
        d = registry.get(mac)
        if d and d.get("hidden") and not p.is_admin:
            continue
        last = wifitest.last(mac)
        out.append({"mac": mac, "name": registry.display_name(d) if d else (h.get("primary_name") or mac),
                    "ip": ipv4_of(h), "icon": (d or {}).get("icon"), **lk,
                    "last_test": last and {"ts": last["ts"], "score": last["score"]}})
    out.sort(key=lambda x: x["signal"])
    return {"devices": out}


@router.post("/wifi-test/{mac}")
async def wifi_test_start(mac: str, request: Request, p: Principal = Depends(auth.member)):
    mac = _mac(mac)
    _fb(request)
    started = request.app.state.wifitest.start(mac, p.name)
    return {"ok": True, "started": started}


@router.get("/wifi-test/{mac}")
def wifi_test_get(mac: str, request: Request, p: Principal = Depends(auth.member)):
    mac = _mac(mac)
    job = request.app.state.wifitest.jobs.get(mac)
    return {"job": job, "last": wifitest.view(wifitest.last(mac), p.user["lang"])}


# ------------------------------------------------------------------ trafic
def _hours(h):
    return max(1, min(int(h or 72), 168))


@router.get("/traffic/device/{mac}")
def traffic_device(mac: str, hours: int = 72, p: Principal = Depends(auth.member)):
    mac = _mac(mac)
    d = registry.get(mac)
    if d and d.get("hidden") and not p.is_admin:
        raise AuthError(404, "not_found")
    return traffic.device(mac, _hours(hours))


@router.get("/traffic/top")
def traffic_top(hours: int = 24, p: Principal = Depends(auth.admin)):
    rows = traffic.top(_hours(hours))
    for r in rows:
        d = registry.get(r["mac"])
        r["name"] = registry.display_name(d) if d else r["mac"]
    return {"hours": _hours(hours), "devices": rows}


@router.get("/traffic/wan")
async def traffic_wan(request: Request, hours: int = 72, p: Principal = Depends(auth.admin)):
    try:
        return await traffic.wan(_fb(request), _hours(hours))
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))


@router.get("/traffic/ports")
async def traffic_ports(request: Request, hours: int = 72, p: Principal = Depends(auth.admin)):
    try:
        return await traffic.ports(_fb(request), _hours(hours))
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))


@router.post("/traffic/sample")
async def traffic_sample(request: Request, p: Principal = Depends(auth.admin)):
    _fb(request)
    n = await request.app.state.devices.refresh_wifi()
    return {"ok": True, "stations": n}
