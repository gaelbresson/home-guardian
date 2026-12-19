"""Commandes Alexa (Smart Home Skill API, version 3) traduites en actions locales.

Chaque voie d'un objet Tuya devient un appareil Alexa (allumer / éteindre, luminosité pour les
ampoules) ; chaque scène devient une scène Alexa. Les ordres passent par le gestionnaire Tuya de
home-guardian, donc en local, sans le cloud de Tuya.
"""

import time
import uuid
from datetime import datetime, timezone

from .. import db, events
from ..devices import registry
from . import oauth

LEVEL_CODES = ("bright_value_v2", "bright_value", "bright_value_1")
LIGHT_CATS = {"dj", "dd", "fwd", "dc", "xdd", "fsd"}
PLUG_CATS = {"cz", "pc"}


def settings():
    s = db.get_setting("alexa") or {}
    return {"exclude": list(s.get("exclude", [])), "scenes": bool(s.get("scenes", True))}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "00Z"


def _hdr(ns, name, corr=None):
    h = {"namespace": ns, "name": name, "messageId": str(uuid.uuid4()), "payloadVersion": "3"}
    if corr:
        h["correlationToken"] = corr
    return h


def error(directive, kind, message):
    hdr = (directive or {}).get("header") or {}
    ev = {"header": _hdr("Alexa", "ErrorResponse", hdr.get("correlationToken")), "payload": {"type": kind, "message": message[:200]}}
    ep = (directive or {}).get("endpoint")
    if ep and ep.get("endpointId"):
        ev["endpoint"] = {"endpointId": ep["endpointId"]}
    return {"event": ev}


def token_of(directive):
    p, ep = directive.get("payload") or {}, directive.get("endpoint") or {}
    for scope in (ep.get("scope"), p.get("scope"), p.get("grantee")):
        if scope and scope.get("token"):
            return scope["token"]
    return None


# ------------------------------------------------------------------ appareils exposés
def _level(d):
    for dp, m in (d.get("mapping") or {}).items():
        if m.get("code") in LEVEL_CODES and m.get("type") == "Integer":
            v = m.get("values") or {}
            return dp, int(v.get("min", 10)), int(v.get("max", 1000))
    return None


def endpoints():
    """[(endpointId, objet Tuya, point de commande, nom)] pour tout ce qui est exposé."""
    from ..home import tuya_store
    ex = set(settings()["exclude"])
    out = []
    for d in tuya_store.all_devices():
        if not d["key_enc"] or d["id"] in ex:
            continue
        dev = registry.get(d["mac"]) if d["mac"] else None
        if dev and dev.get("hidden"):
            continue
        sw = list(tuya_store.switch_points(d))
        name = tuya_store.display_name(d)
        for i, dp in enumerate(sw):
            out.append((f"tuya-{d['id']}-{dp}", d, dp, name if len(sw) == 1 else f"{name} {i + 1}"))
    return out


def _find(eid):
    from ..home import scenes
    if eid.startswith("scene-") and settings()["scenes"]:
        s = scenes.get(eid[6:])
        return ("scene", s) if s else None
    for e in endpoints():
        if e[0] == eid:
            return ("tuya", e)
    return None


def _category(d):
    cat = (d.get("category") or "").lower()
    if cat in LIGHT_CATS or _level(d):
        return "LIGHT"
    if cat in PLUG_CATS:
        return "SMARTPLUG"
    return "SWITCH"


def discover():
    from ..home import scenes, tuya_store
    out = []
    for eid, d, dp, name in endpoints():
        caps = [{"type": "AlexaInterface", "interface": "Alexa", "version": "3"},
                {"type": "AlexaInterface", "interface": "Alexa.PowerController", "version": "3",
                 "properties": {"supported": [{"name": "powerState"}], "proactivelyReported": False, "retrievable": True}},
                {"type": "AlexaInterface", "interface": "Alexa.EndpointHealth", "version": "3",
                 "properties": {"supported": [{"name": "connectivity"}], "proactivelyReported": False, "retrievable": True}}]
        if _level(d) and list(tuya_store.switch_points(d))[0] == dp:       # luminosité sur la première voie
            caps.append({"type": "AlexaInterface", "interface": "Alexa.BrightnessController", "version": "3",
                         "properties": {"supported": [{"name": "brightness"}], "proactivelyReported": False, "retrievable": True}})
        out.append({"endpointId": eid, "manufacturerName": "home-guardian", "friendlyName": name[:128],
                    "description": "Objet piloté en local par home-guardian", "displayCategories": [_category(d)], "capabilities": caps})
    if settings()["scenes"]:
        for s in scenes.all_scenes():
            out.append({"endpointId": f"scene-{s['id']}", "manufacturerName": "home-guardian", "friendlyName": s["name"][:128],
                        "description": "Scène home-guardian", "displayCategories": ["SCENE_TRIGGER"],
                        "capabilities": [{"type": "AlexaInterface", "interface": "Alexa", "version": "3"},
                                         {"type": "AlexaInterface", "interface": "Alexa.SceneController", "version": "3", "supportsDeactivation": False}]})
    from . import gateway
    out += gateway.discovery()
    return out[:300]


def _props(d, dp):
    from ..home import tuya_store
    d = tuya_store.get(d["id"]) or d
    dps = d.get("dps") or {}
    t = _now()
    online = bool(d.get("online")) or not d.get("checks")
    props = [{"namespace": "Alexa.EndpointHealth", "name": "connectivity", "value": {"value": "OK" if online else "UNREACHABLE"},
              "timeOfSample": t, "uncertaintyInMilliseconds": 0}]
    if isinstance(dps.get(dp), bool):
        props.append({"namespace": "Alexa.PowerController", "name": "powerState", "value": "ON" if dps[dp] else "OFF",
                      "timeOfSample": t, "uncertaintyInMilliseconds": 500})
    lv = _level(d)
    if lv and isinstance(dps.get(lv[0]), int):
        pct = round((dps[lv[0]] - lv[1]) * 100 / max(1, lv[2] - lv[1]))
        props.append({"namespace": "Alexa.BrightnessController", "name": "brightness", "value": max(0, min(100, pct)),
                      "timeOfSample": t, "uncertaintyInMilliseconds": 500})
    return props


# ------------------------------------------------------------------ traitement
async def handle(app, body, lambda_secret_ok):
    directive = (body or {}).get("directive") or {}
    hdr = directive.get("header") or {}
    ns, name, corr = hdr.get("namespace"), hdr.get("name"), hdr.get("correlationToken")
    if not lambda_secret_ok:
        return error(directive, "INVALID_AUTHORIZATION_CREDENTIAL", "relay secret mismatch")
    user = oauth.user_for(token_of(directive))
    if not user:
        return error(directive, "INVALID_AUTHORIZATION_CREDENTIAL", "account not linked or token expired")
    actor = f"{user['username']} (Alexa)"
    db.set_setting("alexa_last", {"ts": db.now(), "directive": f"{ns}.{name}"})
    if ns == "Alexa.Authorization" and name == "AcceptGrant":
        from . import gateway
        code = ((directive.get("payload") or {}).get("grant") or {}).get("code")
        if code and all(gateway.client()):
            try:
                await gateway.accept_grant(code)
            except Exception as e:
                gateway._note(last_error=str(e)[:150])
                return {"event": {"header": _hdr("Alexa.Authorization", "ErrorResponse"),
                                  "payload": {"type": "ACCEPT_GRANT_FAILED", "message": "token exchange failed"}}}
        return {"event": {"header": _hdr("Alexa.Authorization", "AcceptGrant.Response"), "payload": {}}}
    if ns == "Alexa.Discovery" and name == "Discover":
        eps = discover()
        events.audit(user["username"], "alexa", "alexa.discover", None, {"endpoints": len(eps)})
        return {"event": {"header": _hdr("Alexa.Discovery", "Discover.Response"), "payload": {"endpoints": eps}}}
    ep = directive.get("endpoint") or {}
    eid = ep.get("endpointId") or ""
    if eid.startswith("hg-presence"):
        from . import gateway
        sn = gateway.sensor(eid)
        if not sn:
            return error(directive, "NO_SUCH_ENDPOINT", "unknown endpoint")
        if ns == "Alexa" and name == "ReportState":
            return {"event": {"header": _hdr("Alexa", "StateReport", corr), "endpoint": {"scope": ep.get("scope"), "endpointId": eid},
                              "payload": {}}, "context": {"properties": gateway.props(sn[2])}}
        return error(directive, "INVALID_DIRECTIVE", f"{ns}.{name} not supported for sensors")
    target = _find(eid)
    if not target:
        return error(directive, "NO_SUCH_ENDPOINT", "unknown endpoint")
    kind, obj = target
    reply_ep = {"scope": ep.get("scope"), "endpointId": eid}
    if kind == "scene":
        if ns == "Alexa.SceneController" and name == "Activate":
            from ..home import scenes
            r = await scenes.run(obj["id"], app.state.tuya, actor, "alexa")
            return {"event": {"header": _hdr("Alexa.SceneController", "ActivationStarted", corr), "endpoint": reply_ep,
                              "payload": {"cause": {"type": "VOICE_INTERACTION"}, "timestamp": _now()}},
                    "context": {}} if r["ok"] else error(directive, "ENDPOINT_UNREACHABLE", "scene failed")
        return error(directive, "INVALID_DIRECTIVE", f"{ns}.{name} not supported for scenes")
    eid_, d, dp, fname = obj
    if ns == "Alexa" and name == "ReportState":
        return {"event": {"header": _hdr("Alexa", "StateReport", corr), "endpoint": reply_ep, "payload": {}},
                "context": {"properties": _props(d, dp)}}
    tuya = app.state.tuya
    want = {}
    if ns == "Alexa.PowerController" and name in ("TurnOn", "TurnOff"):
        r = await tuya.set(d["id"], dp, name == "TurnOn", actor=actor)
        want["powerState"] = "ON" if name == "TurnOn" else "OFF"
    elif ns == "Alexa.BrightnessController" and name in ("SetBrightness", "AdjustBrightness"):
        lv = _level(d)
        if not lv:
            return error(directive, "INVALID_DIRECTIVE", "no brightness on this device")
        dps = d.get("dps") or {}
        cur = round((int(dps.get(lv[0], lv[2])) - lv[1]) * 100 / max(1, lv[2] - lv[1]))
        p = directive.get("payload") or {}
        pct = int(p["brightness"]) if name == "SetBrightness" else cur + int(p.get("brightnessDelta", 0))
        pct = max(1, min(100, pct))
        r = await tuya.set(d["id"], lv[0], round(lv[1] + (lv[2] - lv[1]) * pct / 100), actor=actor)
        want.update(brightness=pct, powerState="ON")
        if not (r and "Error" in r) and dps.get(dp) is not True:          # éteinte ou état inconnu
            r = await tuya.set(d["id"], dp, True, actor=actor)               # régler la luminosité allume l'ampoule
    else:
        return error(directive, "INVALID_DIRECTIVE", f"{ns}.{name} not supported")
    if r and "Error" in r:
        return error(directive, "ENDPOINT_UNREACHABLE", str(r.get("Error"))[:120])
    props = _props(d, dp)
    for pr in props:                         # l'état demandé vient d'être appliqué : on l'annonce tel quel
        if pr["name"] in want:
            pr["value"] = want.pop(pr["name"])
    t = _now()
    for k, v in want.items():
        props.append({"namespace": "Alexa.PowerController" if k == "powerState" else "Alexa.BrightnessController", "name": k,
                      "value": v, "timeOfSample": t, "uncertaintyInMilliseconds": 500})
    return {"event": {"header": _hdr("Alexa", "Response", corr), "endpoint": reply_ep, "payload": {}},
            "context": {"properties": props}}
