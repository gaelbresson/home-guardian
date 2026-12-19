"""API des capteurs (lot 9) : objets suivis, mesures, objets détectés à connecter."""

import re

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import auth, events, security, sensors
from ..auth import AuthError, Principal
from ..devices import registry
from ..sensors import connectors

router = APIRouter(prefix="/api")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def _mac(mac: str) -> str:
    mac = (mac or "").lower()
    if not MAC_RE.match(mac):
        raise AuthError(400, "invalid_value", field="mac")
    return mac


def _tracked(mac):
    d = sensors.get_device(_mac(mac))
    if not d:
        raise AuthError(404, "not_found")
    return d


def hub(request: Request):
    return getattr(request.app.state, "sensors", None)


@router.get("/sensors")
def sensors_list(p: Principal = Depends(auth.member)):
    v = sensors.view(include_candidates=p.is_admin)
    if not p.is_admin:
        for d in v["devices"]:
            d["sensors"] = [s for s in d["sensors"] if not s["hidden"]]
            d.pop("error", None)
    return v


class ConnectIn(BaseModel):
    mac: str = Field(max_length=17)
    key: str | None = Field(None, max_length=100)
    port: int | None = Field(None, ge=1, le=65535)


async def _probe(kind, host, port, key):
    mod = connectors.CONNECTORS[kind]
    try:
        return await mod.probe(host, port, key)
    except mod.ConnectError as e:
        raise AuthError(400 if e.code in mod.AUTH_CODES else 502, "sensor_" + e.code)


@router.post("/sensors/devices")
async def sensors_connect(body: ConnectIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    """Connecte un objet détecté : essai de connexion d'abord, enregistrement ensuite."""
    mac = _mac(body.mac)
    d = registry.get(mac)
    if not d:
        raise AuthError(404, "not_found")
    if d["trust"] == "blocked":
        raise AuthError(409, "sensor_blocked_device")
    kind = connectors.detect(d) or "esphome"
    mod = connectors.CONNECTORS[kind]
    host = connectors.device_ip(d)
    if not host:
        raise AuthError(409, "sensor_no_address")
    try:
        key = mod.check_key(body.key)
    except ValueError as e:
        raise AuthError(400, str(e))
    port = body.port or mod.DEFAULT_PORT
    info = await _probe(kind, host, port, key)
    sensors.register(mac, kind, host, port)
    sensors.set_info(mac, name=info["name"], model=info["model"], version=info["version"])
    sensors.sync_entities(mac, info.pop("mapped"))
    security.set_secret(connectors.secret_name(mac), key)
    events.audit(p.name, p.via, "sensor.connect", mac, {"kind": kind, "host": host, "port": port, "entities": info["entities"]},
                 ip=auth.client_ip(request))
    h = hub(request)
    if h:
        h.follow(mac)
    return {**info, "view": sensors.view(include_candidates=True)}


class DeviceIn(BaseModel):
    enabled: bool | None = None
    key: str | None = Field(None, max_length=100)


@router.put("/sensors/devices/{mac}")
async def sensors_device_edit(mac: str, body: DeviceIn, request: Request, p: Principal = Depends(auth.admin)):
    d = _tracked(mac)
    mod = connectors.CONNECTORS[d["kind"]]
    if body.key is not None:
        auth.sudo(request)                    # changer une clé : mot de passe redemandé
        try:
            key = mod.check_key(body.key)
        except ValueError as e:
            raise AuthError(400, str(e))
        host, port = connectors.SensorHub.address(d["mac"])
        (await _probe(d["kind"], host, port, key)).pop("mapped", None)
        security.set_secret(connectors.secret_name(d["mac"]), key)
        events.audit(p.name, p.via, "sensor.key", d["mac"], ip=auth.client_ip(request))
    if body.enabled is not None:
        sensors.set_enabled(d["mac"], body.enabled)
        events.audit(p.name, p.via, "sensor." + ("enable" if body.enabled else "disable"), d["mac"], ip=auth.client_ip(request))
    h = hub(request)
    if h:
        h.follow(d["mac"]) if sensors.get_device(d["mac"])["enabled"] else h.unfollow(d["mac"])
        if not sensors.get_device(d["mac"])["enabled"]:
            sensors.set_status(d["mac"], "pending")
    return sensors.view(include_candidates=True)


@router.delete("/sensors/devices/{mac}")
def sensors_device_delete(mac: str, request: Request, p: Principal = Depends(auth.admin)):
    d = _tracked(mac)
    h = hub(request)
    if h:
        h.unfollow(d["mac"])
    sensors.remove(d["mac"])
    security.set_secret(connectors.secret_name(d["mac"]), None)
    events.audit(p.name, p.via, "sensor.remove", d["mac"], ip=auth.client_ip(request))
    return sensors.view(include_candidates=True)


class SensorIn(BaseModel):
    label: str | None = Field(None, max_length=80)
    hidden: bool | None = None


@router.patch("/sensors/{mac}/{object_id}")
def sensor_edit(mac: str, object_id: str, body: SensorIn, request: Request, p: Principal = Depends(auth.admin)):
    sid = f"{_mac(mac)}/{object_id}"
    if not sensors.get(sid):
        raise AuthError(404, "not_found")
    s = sensors.edit(sid, body.label, body.hidden)
    events.audit(p.name, p.via, "sensor.edit", sid, body.model_dump(exclude_none=True), ip=auth.client_ip(request))
    return s
