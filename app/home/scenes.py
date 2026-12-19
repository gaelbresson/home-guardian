"""Scènes : une suite d'actions (objets Tuya, services Home Assistant, pauses) lancée d'un geste."""

import asyncio
import json

from .. import db, events, security
from . import ha, tuya_store

MAX_ACTIONS = 40


def _row(r):
    if r:
        r["actions"] = json.loads(r["actions"] or "[]")
    return r


def all_scenes():
    return [_row(r) for r in db.q("SELECT * FROM scenes ORDER BY name")]


def get(sid):
    return _row(db.one("SELECT * FROM scenes WHERE id=?", (sid,)))


def validate(actions):
    clean = []
    for a in actions[:MAX_ACTIONS]:
        k = a.get("kind")
        if k == "tuya" and tuya_store.get(a.get("id")) and isinstance(a.get("dp"), str):
            v = a.get("value")
            if not isinstance(v, (bool, int, str)):
                raise ValueError("scene_invalid")
            clean.append({"kind": "tuya", "id": a["id"], "dp": a["dp"], "value": v})
        elif k == "ha" and a.get("domain") and a.get("service"):
            clean.append({"kind": "ha", "domain": str(a["domain"]), "service": str(a["service"]),
                          "data": a.get("data") if isinstance(a.get("data"), dict) else {}})
        elif k == "delay":
            clean.append({"kind": "delay", "seconds": max(1, min(int(a.get("seconds") or 1), 600))})
        else:
            raise ValueError("scene_invalid")
    return clean


def save(sid, name, icon, actions, actor):
    name = (name or "").strip()[:60]
    if not name:
        raise ValueError("scene_name_required")
    actions = validate(actions or [])
    if sid and get(sid):
        db.run("UPDATE scenes SET name=?, icon=?, actions=?, updated=? WHERE id=?",
               (name, icon, json.dumps(actions), db.now(), sid))
    else:
        sid = "s" + security.new_code(8).lower()
        db.run("INSERT INTO scenes(id, name, icon, actions, created_by, created, updated) VALUES(?,?,?,?,?,?,?)",
               (sid, name, icon, json.dumps(actions), actor, db.now(), db.now()))
    return get(sid)


def delete(sid):
    return db.run("DELETE FROM scenes WHERE id=?", (sid,))


async def run(sid, tuya, actor, source="ui"):
    s = get(sid)
    if not s:
        raise LookupError("not_found")
    results = []
    for a in s["actions"]:
        try:
            if a["kind"] == "tuya":
                r = await tuya.set(a["id"], a["dp"], a["value"], actor=f"scène {s['name']}")
                results.append("error" if r and "Error" in r else "ok")
            elif a["kind"] == "ha":
                await ha.call(a["domain"], a["service"], a.get("data"))
                results.append("ok")
            elif a["kind"] == "delay":
                await asyncio.sleep(a["seconds"])
                results.append("ok")
        except Exception as e:
            results.append(f"error: {e}")
    failed = sum(1 for r in results if r != "ok")
    events.audit(actor, source, "scene.run", s["name"], {"results": results}, "ok" if not failed else "partial")
    events.publish("home.scene", {"name": s["name"], "by": actor, "failed": failed, "total": len(results)},
                   "info" if not failed else "warning")
    return {"ok": not failed, "results": results}
