"""Connecteur ESPHome : API native (port 6053), chiffrée par une clé propre à chaque objet.

La clé est celle de la ligne « api: encryption: key: » du fichier YAML de l'objet. Elle est
gardée chiffrée dans les secrets de home-guardian et n'en ressort jamais. L'objet décrit
lui-même ses entités (capteurs binaires, mesures, textes) puis pousse chaque changement :
rien n'est interrogé en boucle.
"""

import asyncio
import base64
import logging

from . import register, set_info, set_status, sync_entities, update   # noqa: F401  (register : API)

log = logging.getLogger("hg.sensors.esphome")
LABEL = "ESPHome"
DEFAULT_PORT = 6053
KEY_HINT = "api: encryption: key"
MDNS = "_esphomelib._tcp.local"
CONNECT_TIMEOUT = 15
RETRY_MIN, RETRY_MAX, AUTH_RETRY = 5, 300, 30 * 60
AUTH_CODES = {"key_required", "key_invalid", "key_not_needed", "password_required"}

# Fabrique du client : remplacée dans les tests par un faux objet ESPHome.
client_factory = None


class ConnectError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def matches(ports, mdns):
    return DEFAULT_PORT in ports or any(str(t).startswith("_esphomelib") for t in mdns)


def check_key(key):
    """Clé ESPHome : 32 octets en base64. Renvoie la clé nettoyée, None si vide ; ValueError sinon."""
    key = (key or "").strip()
    if not key:
        return None
    try:
        ok = len(base64.b64decode(key, validate=True)) == 32
    except Exception:
        ok = False
    if not ok:
        raise ValueError("sensor_key_format")
    return key


def _client(host, port, key):
    if client_factory:
        return client_factory(host, port, key)
    from aioesphomeapi import APIClient
    return APIClient(host, int(port or DEFAULT_PORT), None, noise_psk=key or None, client_info="home-guardian")


def classify(e):
    name = type(e).__name__
    if isinstance(e, ConnectError):
        return e.code
    if name == "RequiresEncryptionAPIError":
        return "key_required"
    if name in ("InvalidEncryptionKeyAPIError", "EncryptionHelloAPIError"):
        return "key_invalid"
    if name == "EncryptionPlaintextAPIError":
        return "key_not_needed"
    if name == "InvalidAuthAPIError":
        return "password_required"
    if isinstance(e, (asyncio.TimeoutError, TimeoutError, OSError)) or name in ("SocketAPIError", "ResolveAPIError", "TimeoutAPIError"):
        return "unreachable"
    if name == "APIConnectionError" and "timeout" in str(e).lower():
        return "unreachable"
    log.warning("ESPHome : erreur inattendue %s : %s", name, e)
    return "error"


def entity(info):
    """Traduit une entité ESPHome dans le modèle commun ; None pour celles qu'on ne suit pas."""
    cls = type(info).__name__
    kind = {"BinarySensorInfo": "binary", "SwitchInfo": "binary", "SensorInfo": "number",
            "NumberInfo": "number", "TextSensorInfo": "text"}.get(cls)
    if not kind or getattr(info, "disabled_by_default", False):
        return None
    category = getattr(info, "entity_category", 0)
    category = getattr(category, "value", category) or 0
    return {"object_id": info.object_id, "key": info.key, "name": info.name or info.object_id, "kind": kind,
            "unit": getattr(info, "unit_of_measurement", None) or None,
            "device_class": getattr(info, "device_class", None) or None,
            "decimals": getattr(info, "accuracy_decimals", None) if kind == "number" else None,
            # réglages et diagnostics (et les réglables « Number ») : masqués d'office
            "hidden": bool(category) or cls in ("NumberInfo", "SwitchInfo")}


def state_value(st):
    if getattr(st, "missing_state", False):
        return None
    return getattr(st, "state", None)


async def _connect(client, on_stop=None):
    try:
        await client.connect(on_stop=on_stop, login=True)
    except TypeError:                           # versions récentes : plus de paramètre login
        await client.connect(on_stop=on_stop)


async def _close(client):
    try:
        await asyncio.wait_for(client.disconnect(), 5)
    except Exception:
        pass


async def probe(host, port, key):
    """Essai de connexion avant d'enregistrer un objet : nom, modèle et nombre d'entités suivies."""
    client = _client(host, port, key)
    try:
        await asyncio.wait_for(_connect(client), CONNECT_TIMEOUT)
        info = await client.device_info()
        ents, _ = await client.list_entities_services()
    except Exception as e:
        raise ConnectError(classify(e)) from e
    finally:
        await _close(client)
    mapped = [x for x in map(entity, ents) if x]
    return {"name": info.friendly_name or info.name, "model": getattr(info, "model", None),
            "version": getattr(info, "esphome_version", None), "entities": len(mapped),
            "visible": sum(not x["hidden"] for x in mapped), "mapped": mapped}


async def session(mac, host, port, key):
    """Une connexion complète ; rend la main quand l'objet se déconnecte."""
    client = _client(host, port, key)
    stopped = asyncio.Event()

    async def on_stop(expected=False):
        stopped.set()

    try:
        await asyncio.wait_for(_connect(client, on_stop), CONNECT_TIMEOUT)
        info = await client.device_info()
        set_info(mac, host=host, name=info.friendly_name or info.name, model=getattr(info, "model", None),
                 version=getattr(info, "esphome_version", None))
        ents, _ = await client.list_entities_services()
        mapped = [x for x in map(entity, ents) if x]
        sync_entities(mac, mapped)
        keys = {x["key"]: f"{mac}/{x['object_id']}" for x in mapped}
        set_status(mac, "online")

        def on_state(st):
            sid = keys.get(getattr(st, "key", None))
            if sid:
                try:
                    update(sid, state_value(st))
                except Exception:
                    log.exception("ESPHome : valeur de %s", sid)

        r = client.subscribe_states(on_state)
        if asyncio.iscoroutine(r):
            await r
        await stopped.wait()
    finally:
        await _close(client)


async def run(mac, address, key):
    """Tâche permanente d'un objet suivi : se reconnecte seule, espace les essais en cas d'échec."""
    delay = RETRY_MIN
    while True:
        host, port = address(mac)
        try:
            if not host:
                raise ConnectError("no_address")
            await session(mac, host, port, key())
            set_status(mac, "offline", "disconnected")
            delay = RETRY_MIN
        except asyncio.CancelledError:
            raise
        except Exception as e:
            code = classify(e)
            auth = code in AUTH_CODES
            set_status(mac, "auth" if auth else "offline", code)
            delay = AUTH_RETRY if auth else min(delay * 2, RETRY_MAX)
        await asyncio.sleep(delay)
