"""Récupération des clés locales Tuya par QR code Smart Life (repris de home-hub).

Utilise l'API de partage d'appareils de Tuya (celle de l'intégration Tuya officielle de Home
Assistant) : aucun compte développeur nécessaire. Rien de la session cloud n'est conservé :
seules les clés locales et les points de données, enregistrés chiffrés.
"""

import json

import qrcode
import qrcode.image.svg

CLIENT_ID = "HA_3y9q4ak7g4ephrvke"   # identifiant client public de Home Assistant pour cette API
SCHEMA = "haauthorize"
_login = None


def _control():
    global _login
    if _login is None:
        from tuya_sharing import LoginControl
        _login = LoginControl()
    return _login


def start(user_code):
    r = _control().qr_code(CLIENT_ID, SCHEMA, user_code)
    if not r.get("success"):
        raise RuntimeError(r.get("msg") or "Tuya a refusé le code utilisateur")
    token = r["result"]["qrcode"]
    text = "tuyaSmart--qrLogin?token=" + token
    svg = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10).to_string(encoding="unicode")
    return {"token": token, "svg": svg}


def poll(user_code, token):
    """None tant que le QR code n'est pas validé ; ensuite la liste des objets (format tinytuya)."""
    from tuya_sharing import Manager
    ok, info = _control().login_result(token, CLIENT_ID, user_code)
    if not ok:
        return None
    token_info = {k: info.get(k) for k in ("t", "uid", "expire_time", "access_token", "refresh_token")}
    mgr = Manager(CLIENT_ID, user_code, info["terminal_id"], info["endpoint"], token_info)
    mgr.update_device_cache()
    return [to_tinytuya(d) for d in mgr.device_map.values()]


def _parse(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return {}
    return v or {}


def to_tinytuya(d):
    types = {"bool": "Boolean", "boolean": "Boolean", "value": "Integer", "integer": "Integer",
             "enum": "Enum", "string": "String", "json": "Json", "raw": "Raw", "bitmap": "Bitmap"}
    ranges = {**getattr(d, "status_range", {}), **getattr(d, "function", {})}
    mapping = {}
    for dp_id, s in (getattr(d, "local_strategy", None) or {}).items():
        code = s.get("status_code")
        cfg = s.get("config_item", {})
        rng = ranges.get(code)
        t = (rng.type if rng else cfg.get("valueType") or "")
        mapping[str(dp_id)] = {"code": code, "type": types.get(t.lower(), t),
                               "values": _parse(rng.values if rng else cfg.get("valueDesc"))}
    return {"name": d.name, "id": d.id, "key": d.local_key, "ip": getattr(d, "ip", ""),
            "category": getattr(d, "category", ""), "product_name": getattr(d, "product_name", ""),
            "product_id": getattr(d, "product_id", ""), "model": getattr(d, "model", "") or "",
            "mapping": mapping}
