"""Mode vacances : simulation de présence et rapport quotidien.

Simulation : pour chaque lumière choisie, home-guardian apprend des 4 dernières semaines (événements
« home.switch ») à quelles demi-heures elle est habituellement allumée, en semaine et le week-end.
Chaque jour, il en tire un programme avec du hasard (±20 min, certains créneaux sautés). Faute
d'historique suffisant, un programme de soirée plausible est tiré au sort. Les ordres ne sont donnés
qu'aux changements du programme : un allumage manuel (voisin, Alexa) n'est pas contrarié.

Activation : bouton, ou automatique quand personne n'est là depuis N heures (24 par défaut).
Désactivation : bouton, ou automatique au retour du premier.
"""

import asyncio
import logging
import random
import time
from datetime import datetime

from .. import db, events
from . import tuya_store

log = logging.getLogger("hg.vacation")
ACTOR = "vacation"
SLOT = 1800
LEARN_DAYS = 28
LIGHT_CATS = {"kg", "dj", "dd", "fwd", "dc", "xdd", "tgq", "tdq", "fsd"}


def _key(tid, dp):
    return f"{tid}:{dp}"


def candidates():
    """Toutes les voies pilotables : [{key, name, light}]."""
    out = []
    for d in tuya_store.all_devices():
        if not d.get("key_enc"):
            continue
        sw = list(tuya_store.switch_points(d))
        name = tuya_store.display_name(d)
        for i, dp in enumerate(sw):
            out.append({"key": _key(d["id"], dp), "name": name if len(sw) == 1 else f"{name} {i + 1}",
                        "light": (d.get("category") or "").lower() in LIGHT_CATS})
    return out


def settings():
    s = db.get_setting("vacation") or {}
    lights = s.get("lights")
    if lights is None:
        lights = [c["key"] for c in candidates() if c["light"]]
    return {"active": bool(s.get("active")), "since": s.get("since"), "by": s.get("by"), "trigger": s.get("trigger"),
            "auto": bool(s.get("auto", True)), "auto_hours": int(s.get("auto_hours", 24)), "lights": list(lights),
            "report": bool(s.get("report", True)), "report_hour": int(s.get("report_hour", 20))}


def save_settings(**kw):
    s = db.get_setting("vacation") or {}
    keys = {c["key"] for c in candidates()}
    if "lights" in kw and kw["lights"] is not None:
        s["lights"] = [k for k in kw["lights"] if k in keys][:60]
    for k, lo, hi in (("auto_hours", 2, 240), ("report_hour", 0, 23)):
        if kw.get(k) is not None:
            s[k] = max(lo, min(int(kw[k]), hi))
    for k in ("auto", "report"):
        if kw.get(k) is not None:
            s[k] = bool(kw[k])
    db.set_setting("vacation", s)
    return settings()


# ==========================================================================
# Apprentissage et programme du jour
# ==========================================================================
def _weekend(ts):
    return datetime.fromtimestamp(ts).weekday() >= 5


def _slot(ts):
    t = datetime.fromtimestamp(ts)
    return (t.hour * 3600 + t.minute * 60) // SLOT


def learn(key, now=None):
    """{weekend: [48 probabilités]} et nombre de jours observés par type, depuis les commutations."""
    now = now or time.time()
    tid, dp = key.split(":", 1)
    d = tuya_store.get(tid)
    if not d or not d.get("mac"):
        return None, 0
    rows = db.q("SELECT ts, data FROM events WHERE type='home.switch' AND device=? AND ts>? ORDER BY ts",
                (d["mac"], now - LEARN_DAYS * 86400))
    import json
    evs = []
    for r in rows:
        x = json.loads(r["data"])
        if str(x.get("dp")) == dp and ACTOR not in str(x.get("by") or ""):
            evs.append((r["ts"], bool(x.get("on"))))
    first = db.one("SELECT MIN(ts) AS t FROM events WHERE type='home.switch'")["t"] or now
    start = max(first, now - LEARN_DAYS * 86400)
    counts = {False: [0] * 48, True: [0] * 48}
    days = {False: set(), True: set()}
    on_since = None
    state = False
    ts = start - start % SLOT + SLOT // 2
    i = 0
    while ts < now:
        while i < len(evs) and evs[i][0] <= ts:
            state = evs[i][1]
            i += 1
        we = _weekend(ts)
        days[we].add(datetime.fromtimestamp(ts).date())
        if state:
            counts[we][_slot(ts)] += 1
        ts += SLOT
    prof = {we: [counts[we][s] / max(1, len(days[we])) for s in range(48)] for we in (False, True)}
    return prof, min(len(days[False]), len(days[True])) if evs else 0


def _intervals(probs, day0, rnd, threshold=0.3):
    out, s = [], 0
    while s < 48:
        if probs[s] >= threshold:
            e = s
            while e + 1 < 48 and probs[e + 1] >= threshold:
                e += 1
            p = sum(probs[s:e + 1]) / (e - s + 1)
            if rnd.random() < max(p, 0.5):
                a = day0 + s * SLOT + rnd.randint(-20, 20) * 60
                b = day0 + (e + 1) * SLOT + rnd.randint(-20, 20) * 60
                if b - a >= 600:
                    out.append((a, b))
            s = e + 1
        else:
            s += 1
    return out


def plan_day(keys, day0, rnd=None):
    """{clé: [(début, fin)]} pour la journée commençant à day0 (minuit local)."""
    rnd = rnd or random.Random()
    we = _weekend(day0 + 43200)
    plan = {}
    for k in keys:
        prof, days = learn(k, day0)
        if prof and days >= 4 and max(prof[we]) >= 0.15:
            plan[k] = _intervals(prof[we], day0, rnd)
        elif rnd.random() < 0.65:                       # programme de soirée tiré au sort
            a = day0 + 18 * 3600 + 45 * 60 + rnd.randint(0, 60) * 60
            b = day0 + 22 * 3600 + 15 * 60 + rnd.randint(0, 75) * 60
            plan[k] = [(a, b)]
        else:
            plan[k] = []
    return plan


def _midnight(ts):
    t = datetime.fromtimestamp(ts)
    return int(datetime(t.year, t.month, t.day).timestamp())


# ==========================================================================
# Moteur
# ==========================================================================
class Vacation:
    def __init__(self, tuya, telegram=None):
        self.tuya, self.telegram = tuya, telegram
        self.plan, self.plan_day = {}, None
        self.prev: dict[str, bool] = {}
        self.task = None

    async def start(self):
        events.subscribe("presence.", self.on_presence)
        self.task = asyncio.create_task(self._loop(), name="vacation")

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # ------------------------------------------------------------------ marche / arrêt
    def activate(self, by, trigger="manual"):
        s = db.get_setting("vacation") or {}
        if s.get("active"):
            return settings()
        s.update(active=True, since=db.now(), by=by, trigger=trigger, sim_count=0, last_report=None)
        db.set_setting("vacation", s)
        self.plan_day, self.prev = None, {}
        events.publish("vacation.on", {"by": by, "trigger": trigger}, "notice")
        return settings()

    def deactivate(self, by, trigger="manual"):
        s = db.get_setting("vacation") or {}
        if not s.get("active"):
            return settings()
        days = round((db.now() - (s.get("since") or db.now())) / 86400, 1)
        n = s.get("sim_count", 0)
        s.update(active=False, since=None, trigger=None)
        db.set_setting("vacation", s)
        self.plan, self.plan_day, self.prev = {}, None, {}
        events.publish("vacation.off", {"by": by, "trigger": trigger, "days": days, "switches": n}, "notice")
        return settings()

    async def on_presence(self, e):
        st = settings()
        if e["type"] in ("presence.first", "presence.arrive") and st["active"]:
            self.deactivate((e.get("data") or {}).get("name") or "?", "return")
        if e["type"] == "presence.empty":
            db.set_setting("vacation_empty_since", e["ts"])
        elif e["type"] in ("presence.first", "presence.arrive"):
            db.set_setting("vacation_empty_since", None)

    # ------------------------------------------------------------------ boucle
    async def _loop(self):
        await asyncio.sleep(45)
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Mode vacances")
            await asyncio.sleep(60)

    def desired(self, now):
        return {k: any(a <= now < b for a, b in iv) for k, iv in self.plan.items()}

    async def tick(self, now=None):
        from ..auto import presence
        now = now or time.time()
        st = settings()
        if not st["active"]:
            empty = db.get_setting("vacation_empty_since")
            if st["auto"] and empty and presence.any_home() is False and now - empty >= st["auto_hours"] * 3600:
                self.activate("home-guardian", "auto")
                st = settings()
            else:
                return None
        day0 = _midnight(now)
        if self.plan_day != day0:
            self.plan, self.plan_day = await asyncio.to_thread(plan_day, st["lights"], day0), day0
            self.prev = {k: v for k, v in self.desired(now).items() if k in self.prev}
        done = 0
        for k, want in self.desired(now).items():
            before = self.prev.get(k)
            self.prev[k] = want
            if before is None and not want:
                continue                               # premier tour : on n'éteint pas à tort
            if before == want:
                continue
            tid, dp = k.split(":", 1)
            r = await self.tuya.set(tid, dp, want, actor=ACTOR)
            if not (r and "Error" in r):
                done += 1
        if done:
            s = db.get_setting("vacation") or {}
            s["sim_count"] = s.get("sim_count", 0) + done
            db.set_setting("vacation", s)
        await self.maybe_report(now)
        return done

    # ------------------------------------------------------------------ rapport quotidien
    def report_text(self, lang="fr", now=None):
        from ..auto import i18n
        now = now or time.time()
        since = now - 86400
        s = db.get_setting("vacation") or {}
        n = lambda t: db.one("SELECT COUNT(*) AS n FROM events WHERE type=? AND ts>?", (t, since))["n"]
        unknown, outages, alerts = n("device.new"), n("network.outage"), n("network.alert") + n("energy.idle") + n("energy.away_on")
        offline = n("home.offline")
        day = int((now - (s.get("since") or now)) // 86400) + 1
        switches = db.one("SELECT COUNT(*) AS n FROM events WHERE type='home.switch' AND ts>? AND data LIKE ?",
                          (since, f'%"by": "{ACTOR}"%'))["n"]
        calm = not (unknown or outages or alerts or offline)
        lines = ["🏖️ <b>" + i18n.t("vac.rep.title", lang, day=day) + "</b>",
                 i18n.t("vac.rep.calm" if calm else "vac.rep.not_calm", lang),
                 i18n.t("vac.rep.unknown", lang, n=unknown), i18n.t("vac.rep.switches", lang, n=switches)]
        if outages:
            lines.append(i18n.t("vac.rep.outages", lang, n=outages))
        if offline:
            lines.append(i18n.t("vac.rep.offline", lang, n=offline))
        if alerts:
            lines.append(i18n.t("vac.rep.alerts", lang, n=alerts))
        return "\n".join(lines)

    async def maybe_report(self, now):
        st = settings()
        s = db.get_setting("vacation") or {}
        if not st["report"] or not self.telegram or datetime.fromtimestamp(now).hour != st["report_hour"]:
            return False
        today = _midnight(now)
        if (s.get("last_report") or 0) >= today or now - (s.get("since") or now) < 3600:
            return False
        s["last_report"] = int(now)
        db.set_setting("vacation", s)
        for r in self.telegram.recipients("admins", important=True):
            await self.telegram.send(r["chat_id"], self.report_text(r["lang"], now))
        return True

    def view(self, now=None):
        now = now or time.time()
        st = settings()
        s = db.get_setting("vacation") or {}
        names = {c["key"]: c["name"] for c in candidates()}
        today = [{"key": k, "name": names.get(k, k), "slots": [[a, b] for a, b in iv]} for k, iv in self.plan.items()] if st["active"] else []
        return {**st, "candidates": candidates(), "plan": today, "switches": s.get("sim_count", 0),
                "empty_since": db.get_setting("vacation_empty_since")}
