"""API maison (lot 8) : consommation électrique, mode vacances, capteurs de présence pour Alexa."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import auth, events
from ..alexa import gateway
from ..auth import AuthError, Principal
from ..home import energy, vacation

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ consommation
@router.get("/energy")
def energy_get(days: int = 30, p: Principal = Depends(auth.member)):
    return energy.summary(max(7, min(days, 365)))


class EnergyIn(BaseModel):
    price: float | None = Field(None, ge=0, le=5)
    alerts: dict | None = None


@router.put("/energy/settings")
def energy_settings(body: EnergyIn, request: Request, p: Principal = Depends(auth.admin)):
    try:
        s = energy.save_settings(body.price, body.alerts)
    except (TypeError, ValueError):
        raise AuthError(400, "invalid_value")
    events.audit(p.name, p.via, "energy.settings", None, s, ip=auth.client_ip(request))
    return energy.summary()


# ------------------------------------------------------------------ mode vacances
@router.get("/vacation")
def vacation_get(request: Request, p: Principal = Depends(auth.member)):
    return request.app.state.vacation.view()


class VacationSettings(BaseModel):
    lights: list[str] | None = Field(None, max_length=100)
    auto: bool | None = None
    auto_hours: int | None = Field(None, ge=2, le=240)
    report: bool | None = None
    report_hour: int | None = Field(None, ge=0, le=23)


@router.put("/vacation/settings")
def vacation_settings(body: VacationSettings, request: Request, p: Principal = Depends(auth.admin)):
    vacation.save_settings(**body.model_dump())
    events.audit(p.name, p.via, "vacation.settings", None, body.model_dump(exclude_none=True), ip=auth.client_ip(request))
    return request.app.state.vacation.view()


class VacationIn(BaseModel):
    active: bool


@router.post("/vacation")
def vacation_toggle(body: VacationIn, request: Request, p: Principal = Depends(auth.member)):
    v = request.app.state.vacation
    v.activate(p.name) if body.active else v.deactivate(p.name)
    events.audit(p.name, p.via, "vacation." + ("on" if body.active else "off"), None, ip=auth.client_ip(request))
    return v.view()


# ------------------------------------------------------------------ Alexa : capteurs de présence
@router.get("/alexa/presence")
def alexa_presence(p: Principal = Depends(auth.admin)):
    return {**gateway.settings(), **gateway.state(), "sensors": [{"id": e, "name": n, "detected": d} for e, n, d in gateway.sensors()]}


class PresenceIn(BaseModel):
    enabled: bool | None = None
    persons: bool | None = None


@router.put("/alexa/presence")
def alexa_presence_set(body: PresenceIn, request: Request, p: Principal = Depends(auth.admin)):
    gateway.save_settings(body.enabled, body.persons)
    events.audit(p.name, p.via, "alexa.presence", None, body.model_dump(exclude_none=True), ip=auth.client_ip(request))
    return alexa_presence(p)


class LwaIn(BaseModel):
    client_id: str = Field("", max_length=200)
    client_secret: str = Field("", max_length=200)


@router.put("/alexa/presence/client")
def alexa_presence_client(body: LwaIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    if body.client_id and not body.client_id.startswith("amzn1.application-oa2-client."):
        raise AuthError(400, "alexa_bad_client_id")
    gateway.set_client(body.client_id, body.client_secret)
    events.audit(p.name, p.via, "alexa.presence_client", None, {"set": bool(body.client_id)}, ip=auth.client_ip(request))
    return alexa_presence(p)


@router.post("/alexa/presence/test")
async def alexa_presence_test(p: Principal = Depends(auth.admin)):
    ok = 0
    for eid, _, detected in gateway.sensors():
        try:
            ok += bool(await gateway.report(eid, detected))
        except Exception as e:
            gateway._note(last_error=str(e)[:150])
    return {"sent": ok, **gateway.state()}
