"""Home Assistant : entités et services, via l'API REST locale (URL + jeton chiffré)."""

import httpx

from .. import db, security

DOMAINS = ("light", "switch", "fan", "cover", "climate", "media_player", "lock", "vacuum",
           "sensor", "binary_sensor", "scene", "script", "input_boolean")


class HAError(Exception):
    pass


def config():
    tok = bool(security.get_secret("ha_token"))
    return {"url": db.get_setting("ha_url"), "configured": bool(db.get_setting("ha_url") and tok), "has_token": tok}


def set_config(url, token):
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        raise HAError("url_invalid")
    db.set_setting("ha_url", url or None)
    if token is not None:
        security.set_secret("ha_token", token.strip() or None)


async def _req(method, path, **kw):
    url, token = db.get_setting("ha_url"), security.get_secret("ha_token")
    if not (url and token):
        raise HAError("ha_not_configured")
    try:
        async with httpx.AsyncClient(timeout=8, verify=False) as c:
            r = await c.request(method, url + path, headers={"Authorization": "Bearer " + token}, **kw)
    except httpx.HTTPError as e:
        raise HAError(f"Home Assistant injoignable : {e}") from e
    if r.status_code == 401:
        raise HAError("ha_token_refused")
    if r.status_code >= 400:
        raise HAError(f"Home Assistant : HTTP {r.status_code}")
    return r.json() if r.content else {}


async def states():
    return [e for e in await _req("GET", "/api/states") if e["entity_id"].split(".")[0] in DOMAINS]


async def call(domain, service, data=None):
    if not domain.replace("_", "").isalnum() or not service.replace("_", "").isalnum():
        raise HAError("invalid_service")
    return await _req("POST", f"/api/services/{domain}/{service}", json=data or {})


async def test():
    r = await _req("GET", "/api/")
    return r.get("message", "ok")
