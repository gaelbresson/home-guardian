"""API des appareils : liste, fiche, modifications, confiance, blocage, isolement, sondage."""

import re

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..auth import AuthError, Principal
from ..devices import blocking, registry
from ..devices.i18n import kind as tr_kind, localize
from ..freebox.client import FreeboxError

router = APIRouter(prefix="/api")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def _mac(mac: str) -> str:
    mac = mac.lower()
    if not MAC_RE.match(mac):
        raise AuthError(400, "invalid_value", field="mac")
    if not registry.get(mac):
        raise AuthError(404, "not_found")
    return mac


def svc(request: Request):
    return request.app.state.devices


@router.get("/devices")
def list_devices(p: Principal = Depends(auth.member)):
    lang = p.user["lang"]
    items = []
    for d in registry.all_devices():
        i = registry.summary(d)
        i["kind"] = tr_kind(d.get("identity"), lang)
        items.append(i)
    if not p.is_admin:
        items = [i for i in items if not i["hidden"]]
    return {"devices": items, "rooms": registry.rooms(), "status": None}


@router.get("/devices/status")
def devices_status(request: Request, p: Principal = Depends(auth.member)):
    return svc(request).status()


@router.get("/devices/{mac}")
def device_detail(mac: str, p: Principal = Depends(auth.member)):
    mac = _mac(mac)
    prof = localize(registry.profile(mac), p.user["lang"])
    if not p.is_admin:   # un membre voit l'identité, pas les risques ni les services
        prof = {k: v for k, v in prof.items() if k not in ("risks", "services", "probe", "note")}
    from ..home import tuya_store
    t = tuya_store.by_mac(mac)
    prof["tuya_id"] = t["id"] if t and t["key_enc"] else None
    return {"device": prof, "events": events.recent(50, device=mac)}


class DeviceIn(BaseModel):
    name: str | None = Field(None, max_length=80)
    room: str | None = Field(None, max_length=40)
    icon: str | None = Field(None, max_length=20)
    hidden: bool | None = None
    note: str | None = Field(None, max_length=300)


@router.patch("/devices/{mac}")
def update_device(mac: str, body: DeviceIn, request: Request, p: Principal = Depends(auth.admin)):
    mac = _mac(mac)
    fields = body.model_dump(exclude_unset=True)
    d = registry.update(mac, fields)
    events.audit(p.name, p.via, "device.update", mac, fields, ip=auth.client_ip(request))
    return registry.summary(d)


class TrustIn(BaseModel):
    trust: str


@router.post("/devices/{mac}/trust")
def set_trust(mac: str, body: TrustIn, request: Request, p: Principal = Depends(auth.admin)):
    mac = _mac(mac)
    if body.trust not in ("known", "unknown"):
        raise AuthError(400, "invalid_value", field="trust")
    d = registry.get(mac)
    if d["trust"] == "blocked":
        raise AuthError(409, "unblock_first")
    registry.set_trust(mac, body.trust)
    events.audit(p.name, p.via, "device.trust", mac, {"from": d["trust"], "to": body.trust}, ip=auth.client_ip(request))
    events.publish("device.trust_changed", {"name": registry.display_name(d), "trust": body.trust}, "info", device=mac)
    return {"ok": True}


@router.post("/devices/approve-online")
def approve_online(request: Request, p: Principal = Depends(auth.sudo_admin)):
    n = 0
    for d in registry.all_devices():
        if d["active"] and d["trust"] == "unknown":
            registry.set_trust(d["mac"], "known")
            n += 1
    events.audit(p.name, p.via, "device.approve_online", None, {"count": n}, ip=auth.client_ip(request))
    return {"ok": True, "count": n}


async def _fb_action(request, coro):
    fb = request.app.state.freebox
    if fb.state != "connected":
        raise AuthError(503, "freebox_offline")
    if not fb.permissions.get("settings"):
        raise AuthError(403, "freebox_no_settings_permission")
    try:
        return await coro(fb)
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))


@router.post("/devices/{mac}/block")
async def block(mac: str, request: Request, p: Principal = Depends(auth.sudo_admin)):
    """Liste noire : filtrage MAC Wi-Fi + isolement Internet (les deux sont tentés)."""
    mac = _mac(mac)
    d = registry.get(mac)
    report = {}
    try:
        await _fb_action(request, lambda fb: blocking.wifi_block(fb, mac, f"home-guardian {registry.display_name(d)}"))
        registry.set_flags(mac, wifi_blocked=True)
        report["wifi"] = "ok"
    except AuthError as e:
        report["wifi"] = e.detail.get("message") or e.detail["code"]
    try:
        await _fb_action(request, lambda fb: blocking.isolate(fb, mac))
        registry.set_flags(mac, isolated=True)
        report["internet"] = "ok"
    except AuthError as e:
        report["internet"] = e.detail.get("message") or e.detail["code"]
    registry.set_trust(mac, "blocked")
    ok = report["wifi"] == "ok" or report["internet"] == "ok"
    events.audit(p.name, p.via, "device.block", mac, report, "ok" if ok else "partial", ip=auth.client_ip(request))
    events.publish("device.blocked", {"name": registry.display_name(d), **report}, "warning", device=mac)
    return {"ok": ok, "report": report}


@router.post("/devices/{mac}/unblock")
async def unblock(mac: str, request: Request, p: Principal = Depends(auth.sudo_admin)):
    mac = _mac(mac)
    d = registry.get(mac)
    report = {}
    for key, fn, flag in (("wifi", blocking.wifi_unblock, "wifi_blocked"), ("internet", blocking.unisolate, "isolated")):
        try:
            await _fb_action(request, lambda fb, fn=fn: fn(fb, mac))
            registry.set_flags(mac, **{flag: False})
            report[key] = "ok"
        except AuthError as e:
            report[key] = e.detail.get("message") or e.detail["code"]
    registry.set_trust(mac, "unknown")
    events.audit(p.name, p.via, "device.unblock", mac, report, ip=auth.client_ip(request))
    events.publish("device.unblocked", {"name": registry.display_name(d)}, "notice", device=mac)
    return {"ok": True, "report": report}


@router.post("/devices/{mac}/isolate")
async def isolate(mac: str, request: Request, p: Principal = Depends(auth.sudo_admin)):
    mac = _mac(mac)
    d = registry.get(mac)
    await _fb_action(request, lambda fb: blocking.isolate(fb, mac))
    registry.set_flags(mac, isolated=True)
    events.audit(p.name, p.via, "device.isolate", mac, ip=auth.client_ip(request))
    events.publish("device.isolated", {"name": registry.display_name(d)}, "notice", device=mac)
    return {"ok": True}


@router.post("/devices/{mac}/unisolate")
async def unisolate(mac: str, request: Request, p: Principal = Depends(auth.sudo_admin)):
    mac = _mac(mac)
    d = registry.get(mac)
    await _fb_action(request, lambda fb: blocking.unisolate(fb, mac))
    registry.set_flags(mac, isolated=False)
    events.audit(p.name, p.via, "device.unisolate", mac, ip=auth.client_ip(request))
    events.publish("device.unisolated", {"name": registry.display_name(d)}, "notice", device=mac)
    return {"ok": True}


@router.post("/devices/{mac}/probe")
async def probe(mac: str, request: Request, p: Principal = Depends(auth.admin)):
    mac = _mac(mac)
    d = registry.get(mac)
    if not d["active"]:
        raise AuthError(409, "device_offline")
    result = await svc(request).probe_now(mac)
    if result is None:
        raise AuthError(409, "no_ipv4")
    events.audit(p.name, p.via, "device.probe", mac, {"open_ports": result["open_ports"]}, ip=auth.client_ip(request))
    return {"device": localize(registry.profile(mac), p.user["lang"])}


@router.post("/devices/refresh")
async def refresh(request: Request, p: Principal = Depends(auth.admin)):
    fb = request.app.state.freebox
    if fb.state != "connected":
        raise AuthError(503, "freebox_offline")
    try:
        await fb._poll_hosts()
        n = await svc(request).refresh_wifi()
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))
    return {"ok": True, "wifi": n}


class ProbeSetting(BaseModel):
    enabled: bool


@router.put("/devices/settings/probe")
def probe_setting(body: ProbeSetting, request: Request, p: Principal = Depends(auth.admin)):
    db.set_setting("probe_enabled", body.enabled)
    events.audit(p.name, p.via, "settings.probe", None, {"enabled": body.enabled}, ip=auth.client_ip(request))
    return {"ok": True}
