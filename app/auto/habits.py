"""Habitudes apprises : heures où chaque appareil est connecté, volumes envoyés.

Toutes les 5 minutes, chaque appareil connu ajoute un relevé à sa case (heure du jour, semaine
ou week-end). Après LEARN_DAYS jours d'observation, un appareil connecté dans une case où on ne
le voit presque jamais déclenche « device.unusual ». Côté trafic : un envoi d'une heure très
au-dessus de l'habitude de l'appareil déclenche « traffic.spike », et chaque matin les gros
envois nocturnes donnent « traffic.night_upload ».
"""

import asyncio
import logging
import time
from datetime import datetime

from .. import db, events
from ..devices import registry
from ..network import traffic

log = logging.getLogger("hg.habits")
TICK = 300
LEARN_DAYS = 7
RARE = 0.03                 # vu moins de 3 % du temps dans cette case : inhabituel
SPIKE_MIN_MB = 50
SPIKE_FACTOR = 5
_alerted: dict[tuple, float] = {}


def slot_of(ts):
    t = time.localtime(ts)
    return t.tm_hour + (24 if t.tm_wday >= 5 else 0)


def sample(now=None):
    """Un relevé : chaque appareil connu compte une observation, les connectés un « vu »."""
    now = now or time.time()
    slot = slot_of(now)
    devs = registry.all_devices()
    with db.transaction():
        c = db.connect()
        for d in devs:
            c.execute("INSERT INTO habits(mac, slot, seen, total) VALUES(?,?,?,1) "
                      "ON CONFLICT(mac, slot) DO UPDATE SET seen=seen+excluded.seen, total=total+1",
                      (d["mac"], slot, int(bool(d["active"]))))
    if not db.get_setting("habits_since"):
        db.set_setting("habits_since", int(now))
    return [d for d in devs if d["active"]]


def learned(now=None):
    since = db.get_setting("habits_since")
    return bool(since) and (now or time.time()) - since >= LEARN_DAYS * 86400


def profile(mac):
    rows = {r["slot"]: r for r in db.q("SELECT slot, seen, total FROM habits WHERE mac=?", (mac,))}
    week = [round(rows[s]["seen"] / rows[s]["total"], 2) if s in rows and rows[s]["total"] else None for s in range(24)]
    wend = [round(rows[s]["seen"] / rows[s]["total"], 2) if s in rows and rows[s]["total"] else None for s in range(24, 48)]
    since = db.get_setting("habits_since")
    return {"weekday": week, "weekend": wend, "learned": learned(), "since": since,
            "days": round((time.time() - since) / 86400, 1) if since else 0}


def _once(key, every=12 * 3600, now=None):
    now = now or time.time()
    if now - _alerted.get(key, 0) < every:
        return False
    _alerted[key] = now
    return True


def check_unusual(active, now=None):
    now = now or time.time()
    if not learned(now):
        return []
    slot = slot_of(now)
    out = []
    for d in active:
        if d["trust"] == "blocked" or now - (d.get("first_seen") or now) < LEARN_DAYS * 86400:
            continue                     # les nouveaux appareils sont signalés autrement
        r = db.one("SELECT seen, total FROM habits WHERE mac=? AND slot=?", (d["mac"], slot))
        if not r or r["total"] < 20:
            continue
        rate = (r["seen"] - 1) / max(1, r["total"] - 1)          # sans le relevé en cours
        if rate < RARE and _once(("unusual", d["mac"]), now=now):
            out.append(d)
            events.publish("device.unusual", {"name": registry.display_name(d), "hour": time.localtime(now).tm_hour,
                                              "rate": round(rate * 100, 1), "trust": d["trust"]}, "notice", device=d["mac"])
    return out


def check_spikes(now=None):
    now = now or time.time()
    out = []
    rows = db.q("SELECT mac, SUM(up) AS up FROM traffic WHERE ts>? GROUP BY mac", (now - 3600,))
    for r in rows:
        if r["up"] < SPIKE_MIN_MB * 1048576:
            continue
        hist = db.q("SELECT (ts / 3600) AS h, SUM(up) AS up FROM traffic WHERE mac=? AND ts>? AND ts<=? GROUP BY h",
                    (r["mac"], now - 7 * 86400, now - 3600))
        if len(hist) < 24:
            continue                     # pas assez d'historique
        vals = sorted(x["up"] for x in hist)
        p95 = vals[int(0.95 * (len(vals) - 1))]
        if r["up"] > SPIKE_FACTOR * max(p95, 1048576) and _once(("spike", r["mac"]), every=6 * 3600, now=now):
            d = registry.get(r["mac"]) or {"mac": r["mac"]}
            out.append(r["mac"])
            events.publish("traffic.spike", {"name": registry.display_name(d) if registry.get(r["mac"]) else r["mac"],
                                             "mb": round(r["up"] / 1048576), "usual_mb": round(p95 / 1048576, 1),
                                             "trust": d.get("trust")}, "warning", device=r["mac"])
    return out


def check_night(now=None):
    """À 6 h : envois de la nuit au-delà du seuil réglé dans le bilan réseau."""
    now = now or time.time()
    limit = int(db.get_setting("night_upload_mb", 300)) * 1048576
    out = []
    for mac, total in traffic.night_uploads().items():
        if total >= limit and _once(("night", mac), every=20 * 3600, now=now):
            d = registry.get(mac) or {"mac": mac}
            out.append(mac)
            events.publish("traffic.night_upload", {"name": registry.display_name(d) if registry.get(mac) else mac,
                                                    "mb": round(total / 1048576), "limit": limit // 1048576,
                                                    "trust": d.get("trust")}, "warning", device=mac)
    return out


async def loop():
    await asyncio.sleep(90)
    last_night = None
    while True:
        try:
            active = sample()
            check_unusual(active)
            check_spikes()
            today = datetime.now().date()
            if datetime.now().hour == 6 and last_night != today:
                last_night = today
                check_night()
        except Exception:
            log.exception("Habitudes")
        await asyncio.sleep(TICK)
