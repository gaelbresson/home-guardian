"""API de la maison : objets Tuya, liaisons, auto-off, cloud, clés, Home Assistant, scènes, tuiles."""

import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..auth import AuthError, Principal
from ..devices import registry
from ..freebox.client import FreeboxError
from ..home import car, energy, ha, scenes, tuya_login, tuya_store as store

router = APIRouter(prefix="/api/home")
me_router = APIRouter(prefix="/api/me")
CATEGORY_ICON = {"cz": "plug", "pc": "plug", "kg": "switch", "dj": "bulb", "dd": "led", "dc": "led", "fwd": "bulb",
                 "tgq": "bulb", "tgkg": "switch", "xdd": "bulb", "clkg": "switch", "cl": "switch"}


def mgr(request: Request):
    return request.app.state.tuya


def _view(d, request, admin):
    dev = registry.get(d["mac"]) if d["mac"] else None
    watch = mgr(request).watch_status(d["id"])
    online = True if (watch or {}).get("status") == "watching" else (bool(d["online"]) if d["checks"] else None)
    out = {
        "id": d["id"], "name": store.display_name(d), "tuya_name": d["name"], "mac": d["mac"],
        "room": (dev or {}).get("room"), "hidden": bool((dev or {}).get("hidden")),
        "icon": (dev or {}).get("icon") or CATEGORY_ICON.get(d["category"] or "", "plug"),
        "category": d["category"], "product": d["product_name"], "online": online, "last_ok": d["last_ok"],
        "bound": bool(d["ip"]), "mapping": d["mapping"], "dps": d["dps"], "dps_at": d["dps_at"],
        "switches": store.switch_points(d), "auto_off": d["auto_off"],
        "auto_off_pairs": store.auto_off_pairs(d), "watch": watch,
    }
    if admin:
        out.update({"ip": d["ip"], "version": d["version"], "last_error": d["last_error"],
                    "checks": d["checks"], "fails": d["fails"]})
    return out


def _get(tid):
    d = store.get(tid)
    if not d:
        raise AuthError(404, "not_found")
    return d


# ==========================================================================
# Objets Tuya
# ==========================================================================
@router.get("/tuya")
def tuya_list(request: Request, p: Principal = Depends(auth.member)):
    items = [_view(d, request, p.is_admin) for d in store.all_devices() if d["key_enc"]]
    if not p.is_admin:
        items = [i for i in items if not i["hidden"]]
    return {"devices": items, "links": store.links() if p.is_admin else [], "has_keys": store.has_keys(),
            "binding": mgr(request).binding}


@router.get("/tuya-latency")
def tuya_latency(request: Request, days: int = 7, p: Principal = Depends(auth.admin)):
    """Réactivité des objets : temps de réponse relevé à chaque contrôle (interrupteurs : toutes les 5 min)."""
    days = max(1, min(days, 30))
    out = store.latency_summary(days, 1 if days == 1 else 6 if days <= 7 else 24)
    watched = mgr(request).watch_state
    for d in out["devices"]:
        d["watched"] = (watched.get(d["id"]) or {}).get("status") == "watching"
    return out


# déclarée avant /tuya/{tid} : sinon « discover » serait pris pour un identifiant d'objet
@router.post("/tuya/discover")
async def tuya_discover(request: Request, p: Principal = Depends(auth.admin)):
    """Lancée en arrière-plan : essayer chaque clé sur chaque appareil peut prendre plusieurs minutes."""
    import asyncio
    m = mgr(request)
    if not m.binding:
        asyncio.get_running_loop().run_in_executor(None, lambda: m.discover(announce=True))
    return {"ok": True, "running": True}


@router.get("/tuya/{tid}")
async def tuya_state(tid: str, request: Request, p: Principal = Depends(auth.member)):
    _get(tid)
    st = await mgr(request).status(tid)
    if not st or "dps" not in st:
        raise AuthError(502, "tuya_unreachable", message=(st or {}).get("Error", "no response"))
    return _view(store.get(tid), request, p.is_admin)


class SetIn(BaseModel):
    dp: str = Field(max_length=8)
    value: bool | int | str


@router.post("/tuya/{tid}")
async def tuya_set(tid: str, body: SetIn, request: Request, p: Principal = Depends(auth.member)):
    d = _get(tid)
    if body.dp not in d["mapping"]:
        raise AuthError(400, "invalid_value", field="dp")
    r = await mgr(request).set(tid, body.dp, body.value, actor=p.name)
    if r and "Error" in r:
        raise AuthError(502, "tuya_unreachable", message=r["Error"])
    events.audit(p.name, p.via, "home.set", store.display_name(d), {"dp": body.dp, "value": body.value},
                 ip=auth.client_ip(request))
    return {"ok": True, "queued": bool(r and r.get("queued"))}


class AutoOffIn(BaseModel):
    auto_off: dict[str, int]


@router.put("/tuya/{tid}/auto_off")
def tuya_auto_off(tid: str, body: AutoOffIn, request: Request, p: Principal = Depends(auth.admin)):
    d = _get(tid)
    try:
        conf = store.set_auto_off(tid, body.auto_off)
    except ValueError as e:
        raise AuthError(400, str(e))
    mgr(request).watch_sync()
    events.audit(p.name, p.via, "home.auto_off", store.display_name(d), conf, ip=auth.client_ip(request))
    return {"ok": True, "auto_off": conf}


# --- Liaisons ------------------------------------------------------------------
class LinkIn(BaseModel):
    a_id: str
    a_dp: str
    b_id: str
    b_dp: str


@router.post("/links")
def link_add(body: LinkIn, request: Request, p: Principal = Depends(auth.admin)):
    try:
        lid = store.add_link(body.a_id, body.a_dp, body.b_id, body.b_dp)
    except ValueError as e:
        raise AuthError(400, str(e))
    mgr(request).watch_sync()
    events.audit(p.name, p.via, "home.link_add", lid, body.model_dump(), ip=auth.client_ip(request))
    return {"ok": True, "id": lid}


@router.delete("/links/{lid}")
def link_delete(lid: str, request: Request, p: Principal = Depends(auth.admin)):
    store.delete_link(lid)
    mgr(request).watch_sync()
    events.audit(p.name, p.via, "home.link_delete", lid, ip=auth.client_ip(request))
    return {"ok": True}


# --- Coupure du cloud Tuya (profil Freebox) -----------------------------------
def _fb_ready(request):
    fb = request.app.state.freebox
    if fb.state != "connected":
        raise AuthError(503, "freebox_offline")
    return fb


@router.get("/cloud")
async def cloud_get(request: Request, p: Principal = Depends(auth.member)):
    fb = _fb_ready(request)
    try:
        return await mgr(request).cloud_state(fb)
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))


class CloudIn(BaseModel):
    blocked: bool


@router.put("/cloud")
async def cloud_set(body: CloudIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    fb = _fb_ready(request)
    if not fb.permissions.get("settings"):
        raise AuthError(403, "freebox_no_settings_permission")
    try:
        st = await mgr(request).set_cloud(fb, body.blocked)
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))
    events.audit(p.name, p.via, "home.cloud", None, {"blocked": body.blocked}, ip=auth.client_ip(request))
    events.publish("home.cloud", {"blocked": body.blocked, "covered": st["covered"]}, "notice")
    return st


# --- Clés par QR code Smart Life --------------------------------------------------
class TuyaLoginStart(BaseModel):
    user_code: str = Field(min_length=3, max_length=40)


@router.post("/tuya-login/start")
async def tuya_login_start(body: TuyaLoginStart, request: Request, p: Principal = Depends(auth.sudo_admin)):
    import asyncio
    try:
        r = await asyncio.to_thread(tuya_login.start, body.user_code.strip())
    except Exception as e:
        raise AuthError(400, "tuya_login_failed", message=str(e))
    return r


class TuyaLoginPoll(BaseModel):
    user_code: str = Field(max_length=40)
    token: str = Field(max_length=200)


@router.post("/tuya-login/poll")
async def tuya_login_poll(body: TuyaLoginPoll, request: Request, p: Principal = Depends(auth.sudo_admin)):
    import asyncio
    try:
        devs = await asyncio.to_thread(tuya_login.poll, body.user_code.strip(), body.token)
    except Exception as e:
        raise AuthError(502, "tuya_login_failed", message=str(e))
    if devs is None:
        return {"done": False}
    n = store.load_keys(devs, source="qr")
    events.audit(p.name, p.via, "home.tuya_keys", None, {"count": n}, ip=auth.client_ip(request))
    events.publish("home.keys", {"count": n}, "notice")
    asyncio.create_task(asyncio.to_thread(mgr(request).discover))
    return {"done": True, "count": n}


# ==========================================================================
# Home Assistant
# ==========================================================================
@router.get("/ha/config")
def ha_config(p: Principal = Depends(auth.admin)):
    return ha.config()


class HAConfigIn(BaseModel):
    url: str | None = Field(None, max_length=200)
    token: str | None = Field(None, max_length=600)


@router.put("/ha/config")
async def ha_config_set(body: HAConfigIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    try:
        ha.set_config(body.url, body.token)
        msg = await ha.test() if ha.config()["configured"] else None
    except ha.HAError as e:
        raise AuthError(400 if str(e) in ("url_invalid",) else 502, "ha_error", message=str(e))
    events.audit(p.name, p.via, "home.ha_config", body.url, ip=auth.client_ip(request))
    return {"ok": True, "message": msg, **ha.config()}


@router.get("/ha/states")
async def ha_states(p: Principal = Depends(auth.member)):
    if not ha.config()["configured"]:
        return {"configured": False, "entities": []}
    try:
        return {"configured": True, "entities": await ha.states()}
    except ha.HAError as e:
        raise AuthError(502, "ha_error", message=str(e))


class HAServiceIn(BaseModel):
    domain: str = Field(max_length=40)
    service: str = Field(max_length=60)
    data: dict = {}


@router.post("/ha/service")
async def ha_service(body: HAServiceIn, request: Request, p: Principal = Depends(auth.member)):
    try:
        await ha.call(body.domain, body.service, body.data)
    except ha.HAError as e:
        raise AuthError(502, "ha_error", message=str(e))
    events.audit(p.name, p.via, "home.ha_service", f"{body.domain}.{body.service}", body.data, ip=auth.client_ip(request))
    return {"ok": True}


# ==========================================================================
# Scènes
# ==========================================================================
@router.get("/scenes")
def scene_list(p: Principal = Depends(auth.member)):
    return scenes.all_scenes()


class SceneIn(BaseModel):
    name: str = Field(max_length=60)
    icon: str | None = Field(None, max_length=20)
    actions: list[dict] = []


@router.post("/scenes")
def scene_create(body: SceneIn, request: Request, p: Principal = Depends(auth.admin)):
    try:
        s = scenes.save(None, body.name, body.icon, body.actions, p.name)
    except ValueError as e:
        raise AuthError(400, str(e))
    events.audit(p.name, p.via, "scene.create", s["name"], ip=auth.client_ip(request))
    return s


@router.put("/scenes/{sid}")
def scene_update(sid: str, body: SceneIn, request: Request, p: Principal = Depends(auth.admin)):
    if not scenes.get(sid):
        raise AuthError(404, "not_found")
    try:
        s = scenes.save(sid, body.name, body.icon, body.actions, p.name)
    except ValueError as e:
        raise AuthError(400, str(e))
    events.audit(p.name, p.via, "scene.update", s["name"], ip=auth.client_ip(request))
    return s


@router.delete("/scenes/{sid}")
def scene_delete(sid: str, request: Request, p: Principal = Depends(auth.admin)):
    s = scenes.get(sid)
    scenes.delete(sid)
    events.audit(p.name, p.via, "scene.delete", (s or {}).get("name"), ip=auth.client_ip(request))
    return {"ok": True}


@router.post("/scenes/{sid}/run")
async def scene_run(sid: str, request: Request, p: Principal = Depends(auth.member)):
    try:
        return await scenes.run(sid, mgr(request), p.name, p.via)
    except LookupError:
        raise AuthError(404, "not_found")


# ==========================================================================
# Voiture (compte My Dacia)
# ==========================================================================
def _car_view(admin):
    v = {**car.state(), "configured": car.config()["configured"], "price": energy.settings()["price"]}
    if admin:
        v["email"] = car.config()["email"]
    return v


@router.get("/car")
def car_get(p: Principal = Depends(auth.member)):
    return _car_view(p.is_admin)


class CarConfigIn(BaseModel):
    email: str | None = Field(None, max_length=200)
    password: str | None = Field(None, max_length=200)


@router.put("/car/config")
async def car_config_set(body: CarConfigIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    car.set_config(body.email, body.password)
    await request.app.state.car.reset()
    events.audit(p.name, p.via, "home.car_config", body.email, ip=auth.client_ip(request))
    if car.config()["configured"]:
        try:
            await request.app.state.car.refresh()
        except car.CarError as e:
            raise AuthError(400 if str(e) in ("car_login", "car_2fa", "car_no_vehicle") else 502, str(e))
    return _car_view(True)


class CarCommandIn(BaseModel):
    action: Literal["hvac_on", "hvac_off", "charge_start", "charge_stop"]
    temperature: float = Field(21.0, ge=16, le=26)


@router.post("/car/{index}/command")
async def car_command(index: int, body: CarCommandIn, request: Request, p: Principal = Depends(auth.member)):
    try:
        await request.app.state.car.command(index, body.action, body.temperature)
    except car.CarError as e:
        code = e.args[0]
        events.audit(p.name, p.via, "home.car_command", body.action, {"error": code}, result="error", ip=auth.client_ip(request))
        raise AuthError(404 if code == "not_found" else 502, code, message=e.args[1] if len(e.args) > 1 else "")
    events.audit(p.name, p.via, "home.car_command", body.action,
                 {"temperature": body.temperature} if body.action == "hvac_on" else None, ip=auth.client_ip(request))
    return {"ok": True}


@router.get("/car/ledger")
def car_ledger(p: Principal = Depends(auth.member)):
    return car.ledger()


MONTH_RE = r"^20\d\d-(0[1-9]|1[0-2])$"


@router.get("/car/ledger/{end_year}.csv")
def car_ledger_csv(end_year: int, start: str | None = Query(None, pattern=MONTH_RE), end: str | None = Query(None, pattern=MONTH_RE),
                   p: Principal = Depends(auth.member)):
    text = car.ledger_csv(end_year, start, end)
    if text is None:
        raise AuthError(404, "not_found")
    return Response(text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="releve-recharges-{end_year}.csv"'})


@router.get("/car/ledger/{end_year}.pdf")
def car_ledger_pdf(end_year: int, start: str | None = Query(None, pattern=MONTH_RE), end: str | None = Query(None, pattern=MONTH_RE),
                   p: Principal = Depends(auth.member)):
    from ..home import car_report
    data = car_report.build(end_year, start, end)
    if data is None:
        raise AuthError(404, "not_found")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="releve-recharges-{f"{start or str(end_year - 1)}_{end or str(end_year)}" if start or end else f"{end_year - 1}-{end_year}"}.pdf"'})


class LedgerHeaderIn(BaseModel):
    header: str = Field("", max_length=200)


@router.put("/car/ledger/header")
def car_ledger_header(body: LedgerHeaderIn, request: Request, p: Principal = Depends(auth.admin)):
    car.set_header(body.header)
    events.audit(p.name, p.via, "home.car_ledger", "en-tête", ip=auth.client_ip(request))
    return car.ledger()


class LedgerIn(BaseModel):
    uplift: float = Field(ge=0, le=50)


@router.put("/car/ledger")
def car_ledger_set(body: LedgerIn, request: Request, p: Principal = Depends(auth.admin)):
    car.set_uplift(body.uplift)
    events.audit(p.name, p.via, "home.car_ledger", "uplift", {"uplift": body.uplift}, ip=auth.client_ip(request))
    return car.ledger()


class LedgerPriceIn(BaseModel):
    price: float | None = Field(None, ge=0.01, le=2)


@router.put("/car/ledger/prices/{month}")
def car_ledger_price(month: str, body: LedgerPriceIn, request: Request, p: Principal = Depends(auth.admin)):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise AuthError(400, "invalid_value", field="month")
    car.set_price(month, body.price)
    events.audit(p.name, p.via, "home.car_ledger", f"prix {month}", body.model_dump(), ip=auth.client_ip(request))
    return car.ledger()


class LedgerPaidIn(BaseModel):
    amount: float | None = Field(None, ge=0, le=10000)


@router.put("/car/ledger/paid/{month}")
def car_ledger_paid(month: str, body: LedgerPaidIn, request: Request, p: Principal = Depends(auth.admin)):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise AuthError(400, "invalid_value", field="month")
    car.set_paid(month, body.amount)
    events.audit(p.name, p.via, "home.car_ledger", f"versé {month}", body.model_dump(), ip=auth.client_ip(request))
    return car.ledger()


class LedgerPaidYearIn(BaseModel):
    amount: float | None = Field(None, ge=0, le=10000)
    only_empty: bool = True


@router.put("/car/ledger/paid-year/{end_year}")
def car_ledger_paid_year(end_year: int, body: LedgerPaidYearIn, request: Request, p: Principal = Depends(auth.admin)):
    if not 2020 <= end_year <= 2100:
        raise AuthError(400, "invalid_value", field="end_year")
    car.set_paid_year(end_year, body.amount, body.only_empty)
    events.audit(p.name, p.via, "home.car_ledger", f"provision {end_year}", body.model_dump(), ip=auth.client_ip(request))
    return car.ledger()


class LedgerMonthIn(BaseModel):
    count: int | None = Field(None, ge=0, le=200)
    kwh: float | None = Field(None, ge=0, le=5000)


@router.put("/car/ledger/{month}")
def car_ledger_month(month: str, body: LedgerMonthIn, request: Request, p: Principal = Depends(auth.admin)):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise AuthError(400, "invalid_value", field="month")
    car.set_month(month, body.count, body.kwh)
    events.audit(p.name, p.via, "home.car_ledger", month, body.model_dump(), ip=auth.client_ip(request))
    return car.ledger()


@router.post("/car/refresh")
async def car_refresh(request: Request, p: Principal = Depends(auth.member)):
    try:
        await request.app.state.car.refresh(manual=True)
    except car.CarError as e:
        raise AuthError(502, str(e))
    return _car_view(p.is_admin)


# ==========================================================================
# Tuiles du tableau de bord (propres à chaque compte)
# ==========================================================================
TILE_RE = re.compile(r"^(w:(freebox|devices|activity|cloud|network|traffic|presence|report|car)|t:[A-Za-z0-9_-]{6,40}|s:s[a-z0-9]{8}|h:[a-z_]+\.[A-Za-z0-9_]+)$")


def default_tiles(admin):
    tiles = [{"id": "w:network", "size": "M"}, {"id": "w:devices", "size": "M"}, {"id": "w:presence", "size": "M"}, {"id": "w:freebox", "size": "M"}]
    tiles += [{"id": f"s:{s['id']}", "size": "S"} for s in scenes.all_scenes()[:4]]
    tiles += [{"id": f"t:{d['id']}", "size": "S"} for d in store.all_devices() if d["key_enc"]][:8]
    if admin:
        tiles.append({"id": "w:cloud", "size": "S"})
    tiles.append({"id": "w:activity", "size": "L"})
    return tiles


@me_router.get("/tiles")
def get_tiles(p: Principal = Depends(auth.member)):
    prefs = json.loads(p.user["prefs"] or "{}")
    tiles = prefs.get("tiles")
    return {"tiles": tiles if tiles is not None else default_tiles(p.is_admin), "custom": tiles is not None}


class TilesIn(BaseModel):
    tiles: list[dict] | None


@me_router.put("/tiles")
def put_tiles(body: TilesIn, p: Principal = Depends(auth.member)):
    prefs = json.loads(p.user["prefs"] or "{}")
    if body.tiles is None:
        prefs.pop("tiles", None)
    else:
        clean = []
        for t in body.tiles[:60]:
            if TILE_RE.match(str(t.get("id", ""))) and t.get("size", "S") in ("S", "M", "L"):
                clean.append({"id": t["id"], "size": t.get("size", "S")})
        prefs["tiles"] = clean
    db.run("UPDATE users SET prefs=? WHERE id=?", (json.dumps(prefs), p.user["id"]))
    return {"ok": True, "tiles": prefs.get("tiles")}
