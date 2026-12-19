"""Capteurs (lot 9) : objets connectés qui émettent des mesures, quel que soit leur protocole.

Chaque connecteur (ESPHome pour commencer) décrit les entités d'un objet et pousse leurs valeurs ici.
Ce module les range dans un modèle unique :
  sensor_devices  un objet suivi (adresse MAC, connecteur, état de la liaison)
  sensors         ses mesures : binaire (présence, contact…), nombre (température, distance…) ou texte

Événements publiés :
  sensor.on / sensor.off   un capteur binaire change d'état (présence détectée, porte ouverte…)
  sensor.offline           un objet suivi ne répond plus (après avoir répondu)
  sensor.online            il répond de nouveau
  sensor.discovered        un objet capable d'émettre des mesures apparaît sur le réseau

Les nombres et textes ne deviennent pas des événements (certains changent plusieurs fois par
seconde) : leur dernière valeur est gardée en mémoire et écrite en base au plus toutes les
FLUSH_EVERY secondes. Les règles les lisent comme conditions (« si la température dépasse… »).
"""

import asyncio
import json
import logging
import math
import time

from .. import db, events

log = logging.getLogger("hg.sensors")
KINDS = ("binary", "number", "text")
FLUSH_EVERY = 30
OFF_DELAY = 15          # un « plus de présence » n'est annoncé qu'après 15 s sans retour
DISCOVERY_SETTING = "sensors_announced"

_live: dict[str, tuple] = {}        # id -> (valeur, horodatage) les plus récents, pas encore écrits
_announced: dict[str, bool] = {}    # id -> dernier état binaire annoncé par un événement
_pending_off: dict[str, object] = {}  # id -> minuterie de l'annonce « off » différée


# ==========================================================================
# Lecture
# ==========================================================================
def _dev_row(r):
    if r:
        r["enabled"] = bool(r["enabled"])
    return r


def _sensor_row(r):
    if not r:
        return None
    r["hidden"] = bool(r["hidden"])
    r["value"] = json.loads(r["value"]) if r["value"] is not None else None
    live = _live.get(r["id"])
    if live and (r["value_ts"] or 0) <= live[1]:
        r["value"], r["value_ts"] = live
    r["display_name"] = r.get("label") or r["name"]
    return r


def devices():
    return [_dev_row(r) for r in db.q("SELECT * FROM sensor_devices ORDER BY COALESCE(name, mac)")]


def get_device(mac):
    return _dev_row(db.one("SELECT * FROM sensor_devices WHERE mac=?", ((mac or "").lower(),)))


def sensors(mac=None):
    if mac:
        rows = db.q("SELECT * FROM sensors WHERE mac=? ORDER BY kind, name", (mac.lower(),))
    else:
        rows = db.q("SELECT * FROM sensors ORDER BY mac, kind, name")
    return [_sensor_row(r) for r in rows]


def get(sid):
    return _sensor_row(db.one("SELECT * FROM sensors WHERE id=?", (sid,)))


def value(sid):
    """Valeur actuelle d'un capteur (None si inconnue ou si l'objet ne répond pas)."""
    s = get(sid)
    if not s:
        return None
    d = get_device(s["mac"])
    if not d or d["status"] != "online":
        return None
    return s["value"]


def device_name(mac):
    from ..devices import registry
    d = registry.get(mac)
    sd = get_device(mac)
    if d and d.get("name"):
        return d["name"]
    return (sd or {}).get("name") or (registry.display_name(d) if d else mac)


def label(s):
    return f"{device_name(s['mac'])} · {s['display_name']}"


# ==========================================================================
# Objets suivis
# ==========================================================================
def register(mac, kind, host, port):
    mac, now = mac.lower(), db.now()
    db.run("INSERT INTO sensor_devices(mac, kind, host, port, created, updated) VALUES(?,?,?,?,?,?) "
           "ON CONFLICT(mac) DO UPDATE SET kind=excluded.kind, host=excluded.host, port=excluded.port, "
           "enabled=1, updated=excluded.updated", (mac, kind, host, int(port), now, now))
    return get_device(mac)


def remove(mac):
    mac = mac.lower()
    for s in sensors(mac):
        _live.pop(s["id"], None)
        _announced.pop(s["id"], None)
        t = _pending_off.pop(s["id"], None)
        if t:
            t.cancel()
    db.run("DELETE FROM sensor_devices WHERE mac=?", (mac,))


def set_enabled(mac, enabled):
    db.run("UPDATE sensor_devices SET enabled=?, updated=? WHERE mac=?", (int(bool(enabled)), db.now(), mac.lower()))
    return get_device(mac)


def set_info(mac, **info):
    cols = {k: v for k, v in info.items() if k in ("host", "name", "model", "version")}
    if cols:
        db.run("UPDATE sensor_devices SET %s, updated=? WHERE mac=?" % ", ".join(f"{k}=?" for k in cols),
               (*cols.values(), db.now(), mac.lower()))


def set_status(mac, status, error=None):
    """Enregistre l'état de la liaison ; annonce les pertes et les retours."""
    mac = mac.lower()
    d = get_device(mac)
    if not d:
        return
    prev = d["status"]
    now = db.now()
    db.run("UPDATE sensor_devices SET status=?, error=?, connected_at=CASE WHEN ?='online' THEN ? ELSE connected_at END, "
           "updated=? WHERE mac=?", (status, error, status, now, now, mac))
    name = device_name(mac)
    if status == "online" and prev in ("offline",):
        events.publish("sensor.online", {"name": name}, "notice", device=mac)
    elif status == "offline" and prev == "online":
        flush(mac)
        events.publish("sensor.offline", {"name": name}, "warning", device=mac)


# ==========================================================================
# Entités et valeurs
# ==========================================================================
def sync_entities(mac, entities):
    """entities : [{object_id, key, name, kind, unit, device_class, decimals, hidden}] décrits par l'objet.
    Ajoute les nouvelles, met à jour les autres, retire celles qui ont disparu (réglages gardés)."""
    mac = mac.lower()
    seen = set()
    for e in entities:
        if e.get("kind") not in KINDS or not e.get("object_id"):
            continue
        sid = f"{mac}/{e['object_id']}"
        seen.add(sid)
        db.run("INSERT INTO sensors(id, mac, key, name, kind, unit, device_class, decimals, hidden) VALUES(?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT(id) DO UPDATE SET key=excluded.key, name=excluded.name, kind=excluded.kind, unit=excluded.unit, "
               "device_class=excluded.device_class, decimals=excluded.decimals",
               (sid, mac, int(e["key"]), str(e.get("name") or e["object_id"])[:80], e["kind"], e.get("unit") or None,
                e.get("device_class") or None, e.get("decimals"), int(bool(e.get("hidden")))))
    for s in db.q("SELECT id FROM sensors WHERE mac=?", (mac,)):
        if s["id"] not in seen:
            _live.pop(s["id"], None)
            db.run("DELETE FROM sensors WHERE id=?", (s["id"],))
    return len(seen)


def _clean(kind, v):
    if v is None:
        return None
    if kind == "binary":
        return bool(v)
    if kind == "number":
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return None if math.isnan(v) or math.isinf(v) else round(v, 4)
    return str(v)[:200]


def update(sid, v, ts=None):
    """Nouvelle valeur reçue d'un connecteur. Renvoie l'événement publié, le cas échéant."""
    s = db.one("SELECT id, mac, kind, name, label, device_class, hidden, value, value_ts FROM sensors WHERE id=?", (sid,))
    if not s:
        return None
    ts = int(ts or time.time())
    v = _clean(s["kind"], v)
    if s["kind"] != "binary":
        _live[sid] = (v, ts)
        if ts - (s["value_ts"] or 0) >= FLUSH_EVERY:
            _write(sid, v, ts, json.loads(s["value"]) if s["value"] is not None else None)
        return None
    old = json.loads(s["value"]) if s["value"] is not None else None
    if v is None or v == old:
        db.run("UPDATE sensors SET value_ts=? WHERE id=?", (ts, sid))
        return None
    _write(sid, v, ts, old)                 # l'état lu par les conditions est toujours le dernier reçu
    if s["hidden"]:
        return None                         # capteur masqué : pas d'événement
    _announced.setdefault(sid, old)
    timer = _pending_off.pop(sid, None)
    if timer:
        timer.cancel()
    if v:
        return _announce(sid) if _announced[sid] is not True else None
    try:                                    # « off » différé : un passage bref ne fait pas de bruit
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is None or OFF_DELAY <= 0:
        return _announce(sid)
    _pending_off[sid] = loop.call_later(OFF_DELAY, _announce, sid)
    return None


def _announce(sid):
    """Publie l'état binaire actuel d'un capteur s'il diffère du dernier annoncé."""
    _pending_off.pop(sid, None)
    s = db.one("SELECT id, mac, name, label, device_class, value FROM sensors WHERE id=?", (sid,))
    if not s or s["value"] is None:
        return None
    v = json.loads(s["value"])
    if _announced.get(sid) is v:
        return None
    _announced[sid] = v
    return events.publish("sensor.on" if v else "sensor.off", {
        "sensor": sid, "sensor_name": s["label"] or s["name"], "name": device_name(s["mac"]),
        "device_class": s["device_class"]}, device=s["mac"])


def _write(sid, v, ts, old):
    changed = v != old
    db.run("UPDATE sensors SET value=?, value_ts=?, changed_ts=CASE WHEN ? THEN ? ELSE changed_ts END WHERE id=?",
           (json.dumps(v), ts, int(changed), ts, sid))
    _live.pop(sid, None)


def flush(mac=None):
    """Écrit en base les dernières valeurs gardées en mémoire."""
    for sid, (v, ts) in list(_live.items()):
        if mac and not sid.startswith(mac.lower() + "/"):
            continue
        r = db.one("SELECT value FROM sensors WHERE id=?", (sid,))
        if r is None:
            _live.pop(sid, None)
            continue
        _write(sid, v, ts, json.loads(r["value"]) if r["value"] is not None else None)


def edit(sid, label=None, hidden=None):
    if label is not None:
        db.run("UPDATE sensors SET label=? WHERE id=?", (label.strip()[:80] or None, sid))
    if hidden is not None:
        db.run("UPDATE sensors SET hidden=? WHERE id=?", (int(bool(hidden)), sid))
    return get(sid)


# ==========================================================================
# Vue pour l'interface
# ==========================================================================
def view(include_candidates=False):
    from . import connectors
    out = {"devices": [], "candidates": []}
    for d in devices():
        out["devices"].append({**{k: d[k] for k in ("mac", "kind", "host", "port", "name", "model", "version",
                                                   "enabled", "status", "error", "connected_at")},
                               "display_name": device_name(d["mac"]), "sensors": sensors(d["mac"])})
    if include_candidates:
        out["candidates"] = connectors.candidates()
    return out
