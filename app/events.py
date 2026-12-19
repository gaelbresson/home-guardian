"""Bus d'événements et journal d'audit.

Tout fait notable devient un événement daté, enregistré en base et diffusé :
  - aux abonnés internes (moteur de règles, notifications… aux lots suivants) ;
  - aux navigateurs connectés (flux Server-Sent Events).
Le journal d'audit trace chaque action, quel qu'en soit l'auteur.
"""

import asyncio
import json
import logging
from collections import defaultdict

from . import db

log = logging.getLogger("hg.events")

SEVERITIES = ("info", "notice", "warning", "critical")

_subscribers: dict[str, list] = defaultdict(list)   # préfixe de type -> rappels async
_streams: set[asyncio.Queue] = set()                  # files des clients SSE
_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop):
    global _loop
    _loop = loop


def subscribe(prefix: str, callback):
    """callback(event: dict) — coroutine appelée pour chaque événement dont le type commence par prefix."""
    _subscribers[prefix].append(callback)


def publish(type_: str, data: dict | None = None, severity="info", device: str | None = None) -> dict:
    """Enregistre et diffuse un événement. Utilisable depuis n'importe quel fil."""
    assert severity in SEVERITIES, severity
    data = data or {}
    ts = db.now()
    eid = db.run("INSERT INTO events(ts, type, severity, device, data) VALUES(?,?,?,?,?)",
                 (ts, type_, severity, device, json.dumps(data, ensure_ascii=False)))
    event = {"id": eid, "ts": ts, "type": type_, "severity": severity, "device": device, "data": data}
    if _loop is not None and not _loop.is_closed():
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is _loop:
            _dispatch(event)
        else:
            _loop.call_soon_threadsafe(_dispatch, event)
    return event


def _dispatch(event):
    for prefix, callbacks in list(_subscribers.items()):
        if event["type"].startswith(prefix):
            for cb in callbacks:
                asyncio.ensure_future(_safe(cb, event))
    for q in list(_streams):
        try:
            q.put_nowait({"kind": "event", "event": event})
        except asyncio.QueueFull:
            pass


async def _safe(cb, event):
    try:
        await cb(event)
    except Exception:
        log.exception("Abonné en erreur pour %s", event["type"])


def notify_clients(kind: str, payload: dict):
    """Message hors événement pour l'interface (ex. état de la Freebox qui change)."""
    msg = {"kind": kind, **payload}
    if _loop is None or _loop.is_closed():
        return
    def push():
        for q in list(_streams):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass
    _loop.call_soon_threadsafe(push)


def open_stream() -> asyncio.Queue:
    q = asyncio.Queue(maxsize=200)
    _streams.add(q)
    return q


def close_stream(q):
    _streams.discard(q)


def recent(limit=100, before_id=None, device=None, types=None, min_severity=None):
    sql, params = "SELECT * FROM events WHERE 1=1", []
    if before_id:
        sql += " AND id < ?"
        params.append(before_id)
    if device:
        sql += " AND device = ?"
        params.append(device)
    if types:
        sql += " AND (" + " OR ".join("type LIKE ?" for _ in types) + ")"
        params += [t.rstrip("*") + "%" for t in types]
    if min_severity in SEVERITIES:
        sql += " AND severity IN (%s)" % ",".join("?" * len(SEVERITIES[SEVERITIES.index(min_severity):]))
        params += list(SEVERITIES[SEVERITIES.index(min_severity):])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(min(int(limit), 500))
    rows = db.q(sql, params)
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


# ==========================================================================
# Journal d'audit
# ==========================================================================
def audit(actor: str, source: str, action: str, target: str | None = None,
          detail: dict | None = None, result: str = "ok", ip: str | None = None):
    db.run("INSERT INTO audit(ts, actor, source, action, target, detail, result, ip) VALUES(?,?,?,?,?,?,?,?)",
           (db.now(), actor, source, action, target, json.dumps(detail or {}, ensure_ascii=False), result, ip))
    log.info("audit %s/%s %s %s → %s", source, actor, action, target or "", result)


def audit_log(limit=200, before_id=None):
    sql, params = "SELECT * FROM audit", []
    if before_id:
        sql += " WHERE id < ?"
        params.append(before_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(min(int(limit), 500))
    rows = db.q(sql, params)
    for r in rows:
        r["detail"] = json.loads(r["detail"])
    return rows
