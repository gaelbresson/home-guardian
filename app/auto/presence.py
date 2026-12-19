"""Présence : qui est à la maison, d'après les appareils de chaque personne (téléphones surtout).

Un téléphone en veille quitte souvent le Wi-Fi quelques minutes : une personne n'est déclarée
partie qu'après AWAY_AFTER sans aucun de ses appareils connectés. L'arrivée est immédiate.
Événements : presence.arrive, presence.leave, presence.first (premier retour), presence.empty
(tout le monde est parti).
"""

import asyncio
import json
import logging
import time

from .. import db, events, security
from ..devices import registry

log = logging.getLogger("hg.presence")
AWAY_AFTER = 15 * 60            # délai par défaut ; réglable dans la page Présence (away_after())
AWAY_MIN, AWAY_MAX = 3, 60     # minutes


def away_after():
    m = db.get_setting("presence_away_minutes")
    return max(AWAY_MIN, min(int(m), AWAY_MAX)) * 60 if m else AWAY_AFTER
TICK = 60


def _row(r):
    if r:
        r["macs"] = json.loads(r["macs"] or "[]")
        r["home"] = None if r["home"] is None else bool(r["home"])
    return r


def all_persons():
    return [_row(r) for r in db.q("SELECT * FROM persons ORDER BY name")]


def get(pid):
    return _row(db.one("SELECT * FROM persons WHERE id=?", (pid,)))


def save(pid, name, macs, user_id=None):
    name = (name or "").strip()[:40]
    if not name:
        raise ValueError("person_name_required")
    macs = sorted({m.lower() for m in macs or [] if registry.get(m.lower())})[:10]
    if pid and get(pid):
        db.run("UPDATE persons SET name=?, macs=?, user_id=? WHERE id=?", (name, json.dumps(macs), user_id, pid))
    else:
        pid = "p" + security.new_code(7).lower()
        db.run("INSERT INTO persons(id, name, user_id, macs, created) VALUES(?,?,?,?,?)",
               (pid, name, user_id, json.dumps(macs), db.now()))
    return get(pid)


def delete(pid):
    db.run("DELETE FROM persons WHERE id=?", (pid,))


_seen: dict[str, int] = {}      # dernier instant où l'appareil a été vu connecté (relevé à chaque passage)


def _device_here(d, now):
    if not d:
        return False
    if d["active"]:
        _seen[d["mac"]] = now
        return True
    return max(_seen.get(d["mac"], 0), d.get("last_seen") or 0) > now - away_after()


def evaluate(now=None, announce=True):
    """Recalcule la présence de chacun ; renvoie la liste des changements."""
    now = now or db.now()
    changes = []
    before_any = any_home()
    for p in all_persons():
        if not p["macs"]:
            continue
        devs = [registry.get(m) for m in p["macs"]]
        recent = any([_device_here(d, now) for d in devs])
        active = any(d and d["active"] for d in devs)
        if p["home"] is None:
            home = active
        elif p["home"]:
            home = recent                    # on ne déclare le départ qu'après le délai de grâce
        else:
            home = active                    # l'arrivée est immédiate
        if home != p["home"]:
            db.run("UPDATE persons SET home=?, since=? WHERE id=?", (int(home), now, p["id"]))
            db.run("INSERT INTO presence_log(person, ts, home) VALUES(?,?,?)", (p["id"], now, int(home)))
            if p["home"] is not None:
                changes.append((p, home))
    if announce:
        for p, home in changes:
            events.publish("presence.arrive" if home else "presence.leave", {"name": p["name"], "person": p["id"]}, "info")
        after_any = any_home()
        if changes and before_any and not after_any:
            events.publish("presence.empty", {}, "notice")
        elif changes and not before_any and after_any and before_any is not None:
            events.publish("presence.first", {"name": next(p["name"] for p, h in changes if h), "person": next(p["id"] for p, h in changes if h)}, "notice")
    return changes


def any_home():
    ps = [p for p in all_persons() if p["macs"] and p["home"] is not None]
    if not ps:
        return None
    return any(p["home"] for p in ps)


def state():
    ps = all_persons()
    return {"persons": ps, "anyone_home": any_home()}


def at(ts):
    """Présence de chacun à un instant passé (pour la simulation)."""
    out = {}
    for r in db.q("SELECT person, home FROM presence_log WHERE ts<=? ORDER BY ts", (ts,)):
        out[r["person"]] = bool(r["home"])
    return out


async def loop():
    await asyncio.sleep(30)
    while True:
        try:
            evaluate()
        except Exception:
            log.exception("Présence")
        await asyncio.sleep(TICK)
