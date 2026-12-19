"""Consommation électrique des prises qui mesurent la puissance (code Tuya « cur_power »).

Chaque minute, la puissance déjà relevée par home-guardian (contrôle de santé ou connexion
permanente) est intégrée en Wh par heure : aucune requête de plus vers les prises. Le coût suit
le prix du kWh saisi (tarif Base).

Alertes réglables par prise :
  idle    : « ne consomme plus » — allumée mais sous X W depuis N minutes (congélateur, pompe…) ;
  away_on : « allumée sans personne » — au-dessus de X W depuis N minutes alors que personne n'est là.
"""

import asyncio
import logging
import time
from datetime import datetime

from .. import db, events
from . import tuya_store

log = logging.getLogger("hg.energy")
TICK = 60
STALE = 5 * 60                 # relevé trop ancien : on n'invente pas de consommation
DEFAULT_PRICE = 0.2016         # €/kWh, tarif Base réglementé (à ajuster dans l'appli)


def power_point(d):
    """(dp, diviseur) de la puissance instantanée, ou None si la prise ne mesure pas."""
    for dp, m in (d.get("mapping") or {}).items():
        if m.get("code") in ("cur_power", "power", "phase_a_power") and m.get("type") in ("Integer", "Value", None):
            scale = int((m.get("values") or {}).get("scale") or 0)
            return str(dp), 10 ** scale
    return None


def meters():
    return [d for d in tuya_store.all_devices() if d.get("key_enc") and power_point(d)]


def watts(d):
    """Puissance actuelle en W, ou None si inconnue / trop ancienne."""
    pp = power_point(d)
    if not pp:
        return None
    v = (d.get("dps") or {}).get(pp[0])
    if not isinstance(v, (int, float)) or (d.get("dps_at") and time.time() - d["dps_at"] > STALE and not d.get("online")):
        return None
    return round(v / pp[1], 1)


def settings():
    s = db.get_setting("energy") or {}
    return {"price": float(s.get("price", DEFAULT_PRICE)), "alerts": dict(s.get("alerts") or {})}


def save_settings(price=None, alerts=None):
    s = settings()
    if price is not None:
        s["price"] = round(max(0.0, min(float(price), 5.0)), 4)
    if alerts is not None:
        ids = {d["id"] for d in meters()}
        clean = {}
        for tid, a in alerts.items():
            if tid not in ids or not isinstance(a, dict):
                continue
            c = {}
            for k in ("idle", "away_on"):
                x = a.get(k) or {}
                if x.get("enabled"):
                    c[k] = {"enabled": True, "watts": max(0.0, min(float(x.get("watts", 5 if k == "idle" else 20)), 5000)),
                            "minutes": max(5, min(int(x.get("minutes", 120 if k == "idle" else 15)), 2880))}
            if c:
                clean[tid] = c
        s["alerts"] = clean
    db.set_setting("energy", s)
    return s


class Energy:
    def __init__(self):
        self.last: dict[str, tuple[float, float]] = {}      # tid -> (ts, W) du dernier relevé intégré
        self.since: dict[tuple, float] = {}                 # (tid, alerte) -> début de la condition
        self.fired: set = set()
        self.task = None

    async def start(self):
        self.task = asyncio.create_task(self._loop(), name="energy")

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _loop(self):
        await asyncio.sleep(30)
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Consommation")
            await asyncio.sleep(TICK)

    def tick(self, now=None):
        now = now or time.time()
        for d in meters():
            w = watts(d)
            if w is None:
                self.last.pop(d["id"], None)
                continue
            prev = self.last.get(d["id"])
            if prev and 0 < now - prev[0] <= 3 * TICK:
                wh = (prev[1] + w) / 2 * (now - prev[0]) / 3600         # trapèzes
                hour = int(now // 3600 * 3600)
                db.run("INSERT INTO energy_hourly(tid, hour, wh, max_w, n) VALUES(?,?,?,?,1) "
                       "ON CONFLICT(tid, hour) DO UPDATE SET wh=wh+excluded.wh, max_w=MAX(max_w, excluded.max_w), n=n+1",
                       (d["id"], hour, wh, w))
            self.last[d["id"]] = (now, w)
            self._alerts(d, w, now)
        if int(now) % 86400 < TICK:
            db.run("DELETE FROM energy_hourly WHERE hour < ?", (now - 800 * 86400,))

    def _alerts(self, d, w, now):
        from ..auto import presence
        conf = settings()["alerts"].get(d["id"]) or {}
        sw = list(tuya_store.switch_points(d))
        on = bool(sw) and (d.get("dps") or {}).get(sw[0]) is True
        for kind, cond in (("idle", lambda c: on and w < c["watts"]),
                           ("away_on", lambda c: w > c["watts"] and presence.any_home() is False)):
            c = conf.get(kind)
            key = (d["id"], kind)
            if not c or not c.get("enabled") or not cond(c):
                self.since.pop(key, None)
                self.fired.discard(key)
                continue
            start = self.since.setdefault(key, now)
            if now - start >= c["minutes"] * 60 and key not in self.fired:
                self.fired.add(key)
                events.publish("energy." + kind, {"name": tuya_store.display_name(d), "id": d["id"], "watts": w,
                                                  "minutes": int((now - start) // 60)}, "warning", device=d.get("mac"))


# ==========================================================================
# Lecture
# ==========================================================================
def _day_start(ts):
    t = datetime.fromtimestamp(ts)
    return int(datetime(t.year, t.month, t.day).timestamp())


def summary(days=30):
    st = settings()
    now = time.time()
    today = _day_start(now)
    since = today - (days - 1) * 86400
    out = []
    for d in meters():
        rows = db.q("SELECT hour, wh FROM energy_hourly WHERE tid=? AND hour>=?", (d["id"], since))
        daily = {}
        for r in rows:
            k = _day_start(r["hour"])
            daily[k] = daily.get(k, 0) + r["wh"]
        series = [{"day": today - i * 86400, "kwh": round(daily.get(today - i * 86400, 0) / 1000, 3)} for i in range(days - 1, -1, -1)]
        kwh = lambda n: round(sum(x["kwh"] for x in series[-n:]), 3)
        sw = list(tuya_store.switch_points(d))
        out.append({"id": d["id"], "name": tuya_store.display_name(d), "watts": watts(d), "online": bool(d.get("online")),
                    "on": (d.get("dps") or {}).get(sw[0]) if sw else None,
                    "today_kwh": kwh(1), "week_kwh": kwh(7), "month_kwh": kwh(days),
                    "today_eur": round(kwh(1) * st["price"], 2), "week_eur": round(kwh(7) * st["price"], 2),
                    "month_eur": round(kwh(days) * st["price"], 2), "daily": series,
                    "alerts": st["alerts"].get(d["id"], {})})
    total = round(sum(x["month_kwh"] for x in out), 3)
    return {"price": st["price"], "days": days, "devices": out, "total_kwh": total, "total_eur": round(total * st["price"], 2)}
