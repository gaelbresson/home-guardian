"""Capteurs de présence pour Alexa (« Maison occupée », « Gaël à la maison »…).

Exposés comme détecteurs de mouvement : « détecté » = quelqu'un est là. Alexa peut alors lancer
une routine quand le premier arrive ou quand tout le monde est parti. Pour que les changements
soient envoyés à Alexa sans attendre qu'elle demande, il faut :
  1. dans la console Alexa, onglet Permissions : activer « Send Alexa Events » et copier les
     « Alexa Client Id / Client Secret » dans home-guardian (Réglages › Alexa) ;
  2. réactiver la skill dans l'application Alexa : Amazon envoie alors « AcceptGrant », dont le code
     est échangé ici contre des jetons (Login with Amazon) servant à l'Event Gateway (Europe).
"""

import json
import logging
import time
import uuid

import httpx

from .. import db, events, security

log = logging.getLogger("hg.alexa.gw")
LWA_URL = "https://api.amazon.com/auth/o2/token"
EVENTS_URL = "https://api.eu.amazonalexa.com/v3/events"


def settings():
    s = db.get_setting("alexa_presence") or {}
    return {"enabled": bool(s.get("enabled", False)), "persons": bool(s.get("persons", True))}


def save_settings(enabled=None, persons=None):
    s = settings()
    if enabled is not None:
        s["enabled"] = bool(enabled)
    if persons is not None:
        s["persons"] = bool(persons)
    db.set_setting("alexa_presence", s)
    return s


def set_client(cid, secret):
    security.set_secret("alexa_lwa_client_id", (cid or "").strip() or None)
    security.set_secret("alexa_lwa_client_secret", (secret or "").strip() or None)


def client():
    return security.get_secret("alexa_lwa_client_id"), security.get_secret("alexa_lwa_client_secret")


def state():
    cid, sec = client()
    g = db.get_setting("alexa_gw") or {}
    return {"client_set": bool(cid and sec), "granted": bool(security.get_secret("alexa_gw_refresh")),
            "granted_at": g.get("granted_at"), "last_report": g.get("last_report"), "last_error": g.get("last_error")}


def _note(**kw):
    g = db.get_setting("alexa_gw") or {}
    g.update(kw)
    db.set_setting("alexa_gw", g)


async def _lwa(data, http=None):
    cid, sec = client()
    if not (cid and sec):
        raise RuntimeError("alexa_gw_no_client")
    own = http is None
    http = http or httpx.AsyncClient(timeout=10)
    try:
        r = await http.post(LWA_URL, data={**data, "client_id": cid, "client_secret": sec})
    finally:
        if own:
            await http.aclose()
    if r.status_code != 200:
        raise RuntimeError(f"lwa_{r.status_code}: {r.text[:150]}")
    tok = r.json()
    security.set_secret("alexa_gw_access", tok["access_token"])
    if tok.get("refresh_token"):
        security.set_secret("alexa_gw_refresh", tok["refresh_token"])
    _note(access_expires=int(time.time()) + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


async def accept_grant(code, http=None):
    """Appelé quand Amazon envoie AcceptGrant (liaison de la skill avec la permission d'événements)."""
    await _lwa({"grant_type": "authorization_code", "code": code}, http)
    _note(granted_at=db.now(), last_error=None)


async def access_token(http=None):
    g = db.get_setting("alexa_gw") or {}
    tok = security.get_secret("alexa_gw_access")
    if tok and g.get("access_expires", 0) > time.time():
        return tok
    ref = security.get_secret("alexa_gw_refresh")
    if not ref:
        return None
    return await _lwa({"grant_type": "refresh_token", "refresh_token": ref}, http)


# ------------------------------------------------------------------ capteurs
def sensors():
    """[(endpointId, nom, détecté)]."""
    from ..auto import presence
    if not settings()["enabled"]:
        return []
    out = [("hg-presence", "Maison occupée", bool(presence.any_home()))]
    if settings()["persons"]:
        for p in presence.all_persons():
            if p["macs"]:
                out.append((f"hg-presence-{p['id']}", f"{p['name']} à la maison", bool(p["home"])))
    return out


def sensor(eid):
    return next((s for s in sensors() if s[0] == eid), None)


def now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.00Z")


def props(detected):
    t = now_iso()
    return [{"namespace": "Alexa.MotionSensor", "name": "detectionState", "value": "DETECTED" if detected else "NOT_DETECTED",
             "timeOfSample": t, "uncertaintyInMilliseconds": 0},
            {"namespace": "Alexa.EndpointHealth", "name": "connectivity", "value": {"value": "OK"},
             "timeOfSample": t, "uncertaintyInMilliseconds": 0}]


def discovery():
    return [{"endpointId": eid, "manufacturerName": "home-guardian", "friendlyName": name[:128],
             "description": "Présence détectée par home-guardian (téléphones sur le Wi-Fi)", "displayCategories": ["MOTION_SENSOR"],
             "capabilities": [{"type": "AlexaInterface", "interface": "Alexa", "version": "3"},
                              {"type": "AlexaInterface", "interface": "Alexa.MotionSensor", "version": "3",
                               "properties": {"supported": [{"name": "detectionState"}], "proactivelyReported": True, "retrievable": True}},
                              {"type": "AlexaInterface", "interface": "Alexa.EndpointHealth", "version": "3",
                               "properties": {"supported": [{"name": "connectivity"}], "proactivelyReported": True, "retrievable": True}}]}
            for eid, name, _ in sensors()]


async def report(eid, detected, http=None):
    """ChangeReport vers l'Event Gateway d'Amazon."""
    tok = await access_token(http)
    if not tok:
        return False
    p = props(detected)
    body = {"event": {"header": {"namespace": "Alexa", "name": "ChangeReport", "messageId": str(uuid.uuid4()), "payloadVersion": "3"},
                      "endpoint": {"scope": {"type": "BearerToken", "token": tok}, "endpointId": eid},
                      "payload": {"change": {"cause": {"type": "PHYSICAL_INTERACTION"}, "properties": [p[0]]}}},
            "context": {"properties": [p[1]]}}
    own = http is None
    http = http or httpx.AsyncClient(timeout=10)
    try:
        r = await http.post(EVENTS_URL, json=body, headers={"Authorization": f"Bearer {tok}"})
    finally:
        if own:
            await http.aclose()
    if r.status_code not in (200, 202):
        _note(last_error=f"{r.status_code}: {r.text[:150]}")
        log.warning("Alexa Event Gateway : %s %s", r.status_code, r.text[:200])
        if r.status_code == 403:                     # permission retirée ou skill déliée
            security.set_secret("alexa_gw_access", None)
        return False
    _note(last_report=db.now(), last_error=None)
    return True


async def on_presence(e):
    if not settings()["enabled"] or not security.get_secret("alexa_gw_refresh"):
        return
    try:
        for eid, _, detected in sensors():
            if eid == "hg-presence" and e["type"] in ("presence.first", "presence.empty"):
                await report(eid, e["type"] == "presence.first")
            elif e["type"] in ("presence.arrive", "presence.leave") and eid == f"hg-presence-{(e.get('data') or {}).get('person')}":
                await report(eid, e["type"] == "presence.arrive")
    except Exception as ex:
        _note(last_error=str(ex)[:150])
        log.warning("Capteurs Alexa : %s", ex)


def start():
    events.subscribe("presence.", on_presence)
