"""Journal des coupures Internet et des chutes de débit.

Toutes les 30 s : état de la ligne vu par la Freebox (/connection/) et deux sondes vers Internet
(ouverture TCP vers 1.1.1.1 et 9.9.9.9). Deux relevés mauvais de suite ouvrent une coupure, deux
bons la referment : on garde des preuves datées, sans compter les micro-coupures d'une seconde.

Types :
  wan_down    : la Freebox elle-même n'a plus de ligne (fibre / synchronisation) ;
  no_internet : la ligne est montée mais Internet ne répond pas (souci côté opérateur) ;
  local       : ni la Freebox ni Internet ne répondent (souci de réseau local ou du PC).

Toutes les N heures (2 par défaut) : relevé de débit sur un fichier de test de Free. Une valeur
sous 40 % de la médiane des 7 derniers jours, confirmée 10 min plus tard, est notée « débit faible ».
"""

import asyncio
import csv
import io
import json
import logging
import statistics
import time
from datetime import datetime

from .. import db, events
from ..network import measure

log = logging.getLogger("hg.outages")
PROBE_EVERY = 30
CONFIRM = 2                       # relevés consécutifs pour ouvrir / fermer une coupure
TARGETS = (("1.1.1.1", 443), ("9.9.9.9", 443))
SLOW_RATIO = 0.4
RECHECK_SLOW = 600


class Probe:
    """Mesures réelles ; les tests la remplacent."""
    @staticmethod
    def internet():
        """Latence (ms) de la première cible qui répond, ou None."""
        for ip, port in TARGETS:
            ms = measure.tcp_connect(ip, port, timeout=2.5)
            if ms is not None:
                return ms
        return None

    @staticmethod
    def speed():
        return measure.download(3, measure.SPEED_URL_BIG)


def settings():
    s = db.get_setting("outages") or {}
    return {"speed_every_h": int(s.get("speed_every_h", 2))}


def save_settings(speed_every_h):
    s = {"speed_every_h": max(0, min(int(speed_every_h), 24))}
    db.set_setting("outages", s)
    return s


def _close(row, ended, note=None):
    det = json.loads(row["detail"] or "{}")
    if note:
        det["note"] = note
    db.run("UPDATE outages SET ended=?, detail=? WHERE id=?", (ended, json.dumps(det), row["id"]))
    return ended - row["began"]


class Monitor:
    def __init__(self, fb, probe=Probe):
        self.fb, self.probe = fb, probe
        self.bad: list[tuple[int, str]] = []      # relevés mauvais consécutifs (ts, type)
        self.good: list[int] = []
        self.last = {"ts": None, "status": None, "ping_ms": None, "wan": None}
        self.slow_pending = None                   # ts du premier relevé lent, à confirmer
        self.task = None

    # ------------------------------------------------------------------ cycle
    def recover(self):
        """Au démarrage : une coupure restée ouverte (appli arrêtée pendant) est close au dernier relevé."""
        for r in db.q("SELECT * FROM outages WHERE ended IS NULL"):
            _close(r, r["last_seen"], "interrupted")

    async def start(self):
        self.recover()
        self.task = asyncio.create_task(self._loop(), name="outages")

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _loop(self):
        await asyncio.sleep(20)
        while True:
            try:
                await self.tick()
                await self.maybe_speed()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Journal des coupures")
            await asyncio.sleep(PROBE_EVERY)

    # ------------------------------------------------------------------ relevé
    async def wan_state(self):
        if self.fb.state != "connected":
            return None
        try:
            c = await self.fb.get("/connection/") or {}
            return c.get("state")
        except Exception:
            return None

    async def tick(self, now=None):
        now = now or db.now()
        wan = await self.wan_state()
        ping = await asyncio.to_thread(self.probe.internet)
        if ping is not None:
            status = "ok"
        elif wan and wan != "up":
            status = "wan_down"
        elif wan == "up" or self.fb.state == "connected":
            status = "no_internet"
        else:
            status = "local"
        self.last = {"ts": now, "status": status, "ping_ms": ping, "wan": wan}
        cur = db.one("SELECT * FROM outages WHERE ended IS NULL ORDER BY id DESC LIMIT 1")
        if status == "ok":
            self.bad = []
            if cur:
                self.good.append(now)
                if len(self.good) >= CONFIRM:
                    ended = self.good[0]
                    dur = _close(cur, ended)
                    self.good = []
                    events.publish("network.restored", {"kind": cur["kind"], "began": cur["began"], "ended": ended,
                                                        "duration": dur}, "notice")
            return status
        self.good = []
        if cur:
            db.run("UPDATE outages SET last_seen=? WHERE id=?", (now, cur["id"]))
            if status == "wan_down" and cur["kind"] != "wan_down":       # la cause la plus nette l'emporte
                db.run("UPDATE outages SET kind=? WHERE id=?", (status, cur["id"]))
            return status
        self.bad.append((now, status))
        if len(self.bad) >= CONFIRM:
            began = self.bad[0][0]
            kind = "wan_down" if any(k == "wan_down" for _, k in self.bad) else status
            db.run("INSERT INTO outages(began, ended, last_seen, kind, detail) VALUES(?,?,?,?,?)",
                   (began, None, now, kind, json.dumps({"wan": wan})))
            self.bad = []
            events.publish("network.outage", {"kind": kind, "began": began}, "warning")
        return status

    # ------------------------------------------------------------------ débit
    def median_7d(self):
        vals = [r["mbps"] for r in db.q("SELECT mbps FROM speed_samples WHERE ts>? AND mbps IS NOT NULL AND slow=0",
                                         (db.now() - 7 * 86400,))]
        return statistics.median(vals) if len(vals) >= 5 else None

    async def maybe_speed(self, now=None):
        now = now or db.now()
        every = settings()["speed_every_h"]
        if not every or self.last.get("status") != "ok":
            return None
        last = db.one("SELECT ts FROM speed_samples ORDER BY ts DESC LIMIT 1")
        due = not last or now - last["ts"] >= every * 3600
        recheck = self.slow_pending and now - self.slow_pending >= RECHECK_SLOW
        if not (due or recheck):
            return None
        return await self.sample(now)

    async def sample(self, now=None):
        now = now or db.now()
        mbps = await asyncio.to_thread(self.probe.speed)
        med = self.median_7d()
        is_slow = mbps is not None and med is not None and mbps < med * SLOW_RATIO
        flag = 0
        if is_slow and self.slow_pending:
            flag = 1
            self.slow_pending = None
            events.publish("network.slow", {"mbps": mbps, "usual": round(med, 1)}, "warning")
        elif is_slow:
            self.slow_pending = now
        else:
            self.slow_pending = None
        db.run("INSERT OR REPLACE INTO speed_samples(ts, mbps, ping_ms, slow) VALUES(?,?,?,?)",
               (now, mbps, self.last.get("ping_ms"), flag))
        db.run("DELETE FROM speed_samples WHERE ts < ?", (now - 400 * 86400,))
        return {"mbps": mbps, "usual": med, "slow": bool(flag)}


# ==========================================================================
# Lecture
# ==========================================================================
def journal(days=30):
    since = db.now() - days * 86400
    rows = db.q("SELECT id, began, ended, last_seen, kind, detail FROM outages WHERE COALESCE(ended, last_seen) >= ? "
                "ORDER BY began DESC LIMIT 500", (since,))
    now = db.now()
    total = 0
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
        r["duration"] = (r["ended"] or now) - r["began"]
        total += min(r["duration"], (r["ended"] or now) - since)
    speeds = db.q("SELECT ts, mbps, ping_ms, slow FROM speed_samples WHERE ts>=? ORDER BY ts", (since,))
    ok = [s["mbps"] for s in speeds if s["mbps"] is not None]
    return {"days": days, "outages": rows, "count": len(rows), "down_seconds": total,
            "availability": round(100 * (1 - total / (days * 86400)), 3),
            "ongoing": next((r for r in rows if r["ended"] is None), None),
            "speeds": speeds, "speed_median": round(statistics.median(ok), 1) if ok else None,
            "slow_count": sum(1 for s in speeds if s["slow"])}


def _fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S") if ts else ""


def to_csv(days=90, lang="fr"):
    from ..auto import i18n
    j = journal(days)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([i18n.t(k, lang) for k in ("out.csv.type", "out.csv.began", "out.csv.ended", "out.csv.duration", "out.csv.detail")])
    for r in sorted(j["outages"], key=lambda r: r["began"]):
        note = i18n.t("out.interrupted", lang) if r["detail"].get("note") == "interrupted" else ""
        w.writerow([i18n.t("out.kind." + r["kind"], lang), _fmt(r["began"]), _fmt(r["ended"]) or i18n.t("out.ongoing", lang),
                    round(r["duration"] / 60, 1), note])
    for s in j["speeds"]:
        if s["slow"]:
            w.writerow([i18n.t("out.kind.slow", lang), _fmt(s["ts"]), "", "", f"{s['mbps']} Mbit/s"])
    return "﻿" + buf.getvalue()            # BOM : Excel lit les accents
