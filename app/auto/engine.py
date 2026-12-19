"""Moteur de règles : déclencheur → conditions → actions, avec un niveau d'autonomie par règle.

Niveaux :
  observe  : rien n'est fait ni envoyé ; la décision est seulement inscrite au journal.
  notify   : un message (Telegram + fil) décrit ce qui se passe et ce que la règle proposerait.
  confirm  : l'action attend un « Oui » (bouton Telegram ou page Autonomie) ; sans réponse, elle expire.
  auto     : l'action est faite, puis annoncée avec un bouton « Annuler » valable UNDO_WINDOW.

Chaque décision garde de quoi être annulée (débloquer, rallumer, remettre l'état précédent).
La simulation rejoue les événements enregistrés pour montrer quand une règle se serait déclenchée.
"""

import asyncio
import json
import logging
import time
from datetime import datetime

from .. import db, events, security
from ..devices import blocking, registry
from ..freebox.client import FreeboxError
from . import i18n, presence

log = logging.getLogger("hg.rules")
AUTONOMY = ("observe", "notify", "confirm", "auto")
CONFIRM_WINDOW = 30 * 60
UNDO_WINDOW = 30 * 60
EVENT_TRIGGERS = ("device.new", "device.reachable", "device.unreachable", "device.unusual", "traffic.spike",
                  "traffic.night_upload", "home.offline", "home.switch", "network.alert",
                  "presence.arrive", "presence.leave", "presence.empty", "presence.first",
                  "network.outage", "network.restored", "network.slow", "system.health", "backup.failed",
                  "energy.idle", "energy.away_on", "vacation.on", "vacation.off",
                  "sensor.on", "sensor.off", "sensor.offline", "sensor.discovered")
DEVICE_TRIGGERS = {"device.new", "device.reachable", "device.unreachable", "device.unusual", "traffic.spike", "traffic.night_upload"}
SENSOR_TRIGGERS = {"sensor.on", "sensor.off"}
CONDITIONS = ("nobody_home", "someone_home", "person_home", "person_away", "time_between", "device_trust",
              "sensor_on", "sensor_off", "sensor_above", "sensor_below")
ACTIONS = ("notify", "block_device", "isolate_device", "tuya_set", "scene", "ha_service", "checkup")
EFFECTFUL = set(ACTIONS) - {"notify"}
TRUSTS = ("unknown", "known", "blocked")


# ==========================================================================
# Validation et stockage
# ==========================================================================
def _hhmm(s):
    try:
        h, m = str(s).split(":")
        h, m = int(h), int(m)
        assert 0 <= h < 24 and 0 <= m < 60
        return f"{h:02d}:{m:02d}"
    except Exception:
        raise ValueError("rule_invalid")


def _sensor(sid, kind=None):
    from .. import sensors
    s = sensors.get(str(sid or ""))
    if not s or (kind and s["kind"] != kind):
        raise ValueError("rule_invalid")
    return s["id"]


def validate(trigger, conditions, actions, autonomy, recipients, cooldown):
    from ..home import scenes, tuya_store
    if autonomy not in AUTONOMY or recipients not in ("admins", "all"):
        raise ValueError("rule_invalid")
    tt = (trigger or {}).get("type")
    if tt == "schedule":
        days = sorted({int(x) for x in trigger.get("days") or range(7) if 0 <= int(x) <= 6})
        trig = {"type": "schedule", "time": _hhmm(trigger.get("time")), "days": days or list(range(7))}
    elif tt in EVENT_TRIGGERS:
        trig = {"type": tt}
        if trigger.get("device"):
            if tt not in DEVICE_TRIGGERS or not registry.get(str(trigger["device"]).lower()):
                raise ValueError("rule_invalid")
            trig["device"] = str(trigger["device"]).lower()
        if trigger.get("trust"):
            if trigger["trust"] not in TRUSTS:
                raise ValueError("rule_invalid")
            trig["trust"] = trigger["trust"]
        if trigger.get("person"):
            if not presence.get(trigger["person"]):
                raise ValueError("rule_invalid")
            trig["person"] = trigger["person"]
        if trigger.get("sensor"):
            if tt not in SENSOR_TRIGGERS:
                raise ValueError("rule_invalid")
            trig["sensor"] = _sensor(trigger["sensor"], "binary")
        if trigger.get("for_minutes"):
            if tt not in SENSOR_TRIGGERS:
                raise ValueError("rule_invalid")
            trig["for_minutes"] = max(0, min(int(trigger["for_minutes"]), 240))    # état tenu au moins N minutes
    else:
        raise ValueError("rule_invalid")
    conds = []
    for c in (conditions or [])[:8]:
        k = c.get("kind")
        if k in ("nobody_home", "someone_home"):
            conds.append({"kind": k})
        elif k in ("person_home", "person_away") and presence.get(c.get("person")):
            conds.append({"kind": k, "person": c["person"]})
        elif k == "time_between":
            conds.append({"kind": k, "from": _hhmm(c.get("from")), "to": _hhmm(c.get("to"))})
        elif k == "device_trust" and c.get("trust") in TRUSTS:
            conds.append({"kind": k, "trust": c["trust"]})
        elif k in ("sensor_on", "sensor_off"):
            conds.append({"kind": k, "sensor": _sensor(c.get("sensor"), "binary")})
        elif k in ("sensor_above", "sensor_below"):
            try:
                v = float(c.get("value"))
            except (TypeError, ValueError):
                raise ValueError("rule_invalid")
            conds.append({"kind": k, "sensor": _sensor(c.get("sensor"), "number"), "value": v})
        else:
            raise ValueError("rule_invalid")
    acts = []
    for a in (actions or [])[:10]:
        k = a.get("kind")
        if k == "notify":
            acts.append({"kind": k, "text": str(a.get("text") or "")[:300]})
        elif k in ("block_device", "isolate_device"):
            if tt not in DEVICE_TRIGGERS:
                raise ValueError("rule_needs_device")
            acts.append({"kind": k})
        elif k == "tuya_set" and tuya_store.get(a.get("id")) and isinstance(a.get("dp"), str) and isinstance(a.get("value"), (bool, int)):
            acts.append({"kind": k, "id": a["id"], "dp": a["dp"], "value": a["value"]})
        elif k == "scene" and scenes.get(a.get("id")):
            acts.append({"kind": k, "id": a["id"]})
        elif k == "ha_service" and a.get("entity_id") and a.get("service") in ("turn_on", "turn_off", "toggle"):
            acts.append({"kind": k, "entity_id": str(a["entity_id"])[:80], "service": a["service"]})
        elif k == "checkup":
            acts.append({"kind": k})
        else:
            raise ValueError("rule_invalid")
    if not acts:
        raise ValueError("rule_no_action")
    return trig, conds, acts, max(0, min(int(cooldown or 0), 7 * 86400))


def _row(r):
    if r:
        for k in ("trigger", "conditions", "actions"):
            r[k] = json.loads(r[k])
        r["enabled"] = bool(r["enabled"])
    return r


def all_rules():
    return [_row(r) for r in db.q("SELECT * FROM rules ORDER BY created")]


def get(rid):
    return _row(db.one("SELECT * FROM rules WHERE id=?", (rid,)))


def save(rid, body, actor):
    name = (body.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("rule_name_required")
    trig, conds, acts, cd = validate(body.get("trigger"), body.get("conditions"), body.get("actions"),
                                     body.get("autonomy", "notify"), body.get("recipients", "admins"), body.get("cooldown", 600))
    vals = (name, int(bool(body.get("enabled", True))), json.dumps(trig), json.dumps(conds), json.dumps(acts),
            body.get("autonomy", "notify"), body.get("recipients", "admins"), cd, db.now())
    if rid and get(rid):
        db.run("UPDATE rules SET name=?, enabled=?, trigger=?, conditions=?, actions=?, autonomy=?, recipients=?, cooldown=?, updated=? WHERE id=?",
               (*vals, rid))
    else:
        rid = "r" + security.new_code(8).lower()
        db.run("INSERT INTO rules(name, enabled, trigger, conditions, actions, autonomy, recipients, cooldown, updated, id, created_by, created, template) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (*vals, rid, actor, db.now(), body.get("template")))
    return get(rid)


def patch(rid, enabled=None, autonomy=None):
    if enabled is not None:
        db.run("UPDATE rules SET enabled=?, updated=? WHERE id=?", (int(enabled), db.now(), rid))
    if autonomy is not None:
        if autonomy not in AUTONOMY:
            raise ValueError("rule_invalid")
        r = get(rid)
        if autonomy != "observe" and not r["actions"]:
            raise ValueError("rule_no_action")
        db.run("UPDATE rules SET autonomy=?, updated=? WHERE id=?", (autonomy, db.now(), rid))
    return get(rid)


def delete(rid):
    db.run("DELETE FROM rules WHERE id=?", (rid,))


TEMPLATES = [
    {"template": "new_device", "name": "Nouvel appareil sur le réseau", "trigger": {"type": "device.new"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True},
    {"template": "unknown_away", "name": "Appareil inconnu pendant l'absence : le bloquer", "trigger": {"type": "device.new"},
     "conditions": [{"kind": "nobody_home"}], "actions": [{"kind": "block_device"}], "autonomy": "confirm", "enabled": False, "cooldown": 0},
    {"template": "blocked_back", "name": "Un appareil bloqué revient", "trigger": {"type": "device.reachable", "trust": "blocked"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True},
    {"template": "tuya_offline", "name": "Objet connecté hors ligne", "trigger": {"type": "home.offline"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 3600},
    {"template": "network_alert", "name": "Nouveau point critique dans le bilan réseau", "trigger": {"type": "network.alert"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True},
    {"template": "traffic_spike", "name": "Envoi de données inhabituel", "trigger": {"type": "traffic.spike"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True},
    {"template": "night_upload", "name": "Gros envoi pendant la nuit", "trigger": {"type": "traffic.night_upload"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True},
    {"template": "unusual_hour", "name": "Appareil connecté à une heure inhabituelle", "trigger": {"type": "device.unusual"},
     "actions": [{"kind": "notify"}], "autonomy": "observe", "enabled": True},
    {"template": "internet_back", "name": "Internet est revenu après une coupure", "trigger": {"type": "network.restored"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 0},
    {"template": "internet_slow", "name": "Débit Internet anormalement faible", "trigger": {"type": "network.slow"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 6 * 3600},
    {"template": "system_health", "name": "Problème de fonctionnement de home-guardian", "trigger": {"type": "system.health"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 0},
    {"template": "backup_failed", "name": "Sauvegarde ratée", "trigger": {"type": "backup.failed"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 3600},
    {"template": "energy_idle", "name": "Un appareil ne consomme plus", "trigger": {"type": "energy.idle"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 3600},
    {"template": "energy_away_on", "name": "Appareil allumé alors que personne n'est là", "trigger": {"type": "energy.away_on"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 3600},
    {"template": "vacation_on", "name": "Mode vacances activé", "trigger": {"type": "vacation.on"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 0},
    {"template": "vacation_off", "name": "Fin du mode vacances", "trigger": {"type": "vacation.off"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 0},
    {"template": "sensor_discovered", "name": "Nouvel objet à capteurs détecté", "trigger": {"type": "sensor.discovered"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 0},
    {"template": "sensor_offline", "name": "Un capteur ne répond plus", "trigger": {"type": "sensor.offline"},
     "actions": [{"kind": "notify"}], "autonomy": "notify", "enabled": True, "cooldown": 3600},
    {"template": "all_left_checkup", "name": "Tout le monde est parti : bilan réseau", "trigger": {"type": "presence.empty"},
     "actions": [{"kind": "checkup"}], "autonomy": "confirm", "enabled": False},
]


LOT5_TEMPLATES = {"new_device", "unknown_away", "blocked_back", "tuya_offline", "network_alert", "traffic_spike",
                  "night_upload", "unusual_hour", "all_left_checkup"}


def seed_templates():
    """Règles de départ, une fois chacune (y compris celles des lots suivants) : les alertes simples
    actives, les actions fortes à activer soi-même. Une règle supprimée n'est pas recréée."""
    done = db.get_setting("rules_seeded_templates")
    if done is None:
        done = sorted(LOT5_TEMPLATES) if db.get_setting("rules_seeded") else []
    n = 0
    for tpl in TEMPLATES:
        if tpl["template"] in done:
            continue
        save(None, {"cooldown": 600, "conditions": [], **tpl}, "home-guardian")
        done.append(tpl["template"])
        n += 1
    db.set_setting("rules_seeded_templates", done)
    db.set_setting("rules_seeded", db.get_setting("rules_seeded") or db.now())
    return n


# ==========================================================================
# Évaluation
# ==========================================================================
def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _in_window(ts, a, b):
    lt = time.localtime(ts)
    now, fa, fb = lt.tm_hour * 60 + lt.tm_min, _minutes(a), _minutes(b)
    return fa <= now < fb if fa <= fb else (now >= fa or now < fb)      # fenêtre qui passe minuit


def trigger_matches(rule, e):
    tr = rule["trigger"]
    if tr["type"] != e["type"]:
        return False
    if tr.get("device") and tr["device"] != e.get("device"):
        return False
    if tr.get("person") and tr["person"] != (e.get("data") or {}).get("person"):
        return False
    if tr.get("sensor") and tr["sensor"] != (e.get("data") or {}).get("sensor"):
        return False
    if tr.get("trust"):
        d = registry.get(e.get("device")) if e.get("device") else None
        trust = (e.get("data") or {}).get("trust") or (d or {}).get("trust")
        if trust != tr["trust"]:
            return False
    return True


def conditions_ok(rule, e, ts=None, pres=None):
    """pres : {personne: à la maison} (état passé pour la simulation, présent sinon)."""
    ts = ts or e.get("ts") or time.time()
    if pres is None:
        pres = {p["id"]: p["home"] for p in presence.all_persons() if p["macs"] and p["home"] is not None}
    for c in rule["conditions"]:
        k = c["kind"]
        if k == "nobody_home" and (not pres or any(pres.values())):
            return False
        if k == "someone_home" and not any(pres.values()):
            return False
        if k == "person_home" and not pres.get(c["person"]):
            return False
        if k == "person_away" and pres.get(c["person"]) is not False:
            return False
        if k == "time_between" and not _in_window(ts, c["from"], c["to"]):
            return False
        if k == "device_trust":
            d = registry.get(e.get("device")) if e.get("device") else None
            if not d or d["trust"] != c["trust"]:
                return False
        if k.startswith("sensor_"):
            from .. import sensors
            v = sensors.value(c["sensor"])           # None : inconnu ou objet injoignable → condition fausse
            if k == "sensor_on" and v is not True:
                return False
            if k == "sensor_off" and v is not False:
                return False
            num = isinstance(v, (int, float)) and not isinstance(v, bool)
            if k == "sensor_above" and not (num and v > c["value"]):
                return False
            if k == "sensor_below" and not (num and v < c["value"]):
                return False
    return True


def action_text(a, ctx, lang):
    from ..home import scenes, tuya_store
    name = (ctx.get("data") or {}).get("name") or ctx.get("device") or "?"
    k = a["kind"]
    if k == "notify":
        return a.get("text") or ""
    if k in ("block_device", "isolate_device"):
        return i18n.t("auto.act." + k, lang, name=name)
    if k == "tuya_set":
        d = tuya_store.get(a["id"])
        dn = tuya_store.display_name(d) if d else a["id"]
        if isinstance(a["value"], bool):
            return i18n.t("auto.act.tuya_" + ("on" if a["value"] else "off"), lang, name=dn)
        return i18n.t("auto.act.tuya_value", lang, name=dn, value=a["value"])
    if k == "scene":
        s = scenes.get(a["id"])
        return i18n.t("auto.act.scene", lang, name=(s or {}).get("name", "?"))
    if k == "ha_service":
        return i18n.t("auto.act.ha_" + a["service"], lang, name=a["entity_id"])
    return i18n.t("auto.act." + k, lang)


class Engine:
    def __init__(self, fb, tuya=None, checkup=None, notifier=None):
        self.fb, self.tuya, self.checkup, self.notifier = fb, tuya, checkup, notifier
        self.last: dict[tuple, float] = {}       # (règle, appareil) -> dernier déclenchement
        self.held: dict[tuple, asyncio.Task] = {}  # (règle, capteur) -> attente « état tenu N minutes »
        self.tasks = []

    # ------------------------------------------------------------------ cycle
    async def start(self):
        seed_templates()
        events.subscribe("", self.on_event)
        self.tasks = [asyncio.create_task(self._clock(), name="rules-clock")]

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def on_event(self, e):
        if e["type"] not in EVENT_TRIGGERS:
            return
        if e["type"] in SENSOR_TRIGGERS:
            self._cancel_held(e)
        for rule in all_rules():
            if rule["enabled"] and trigger_matches(rule, e):
                if rule["trigger"].get("for_minutes") and e["type"] in SENSOR_TRIGGERS:
                    self._hold(rule, e)
                elif conditions_ok(rule, e):
                    await self.fire(rule, e)

    # ------------------------------------------------------------------ « pendant au moins N minutes »
    def _cancel_held(self, e):
        """Le capteur a changé d'état : les attentes de l'état inverse sont abandonnées."""
        sid = (e.get("data") or {}).get("sensor")
        for (rid, s), task in list(self.held.items()):
            if s == sid:
                task.cancel()
                self.held.pop((rid, s), None)

    def _hold(self, rule, e, delay=None):
        sid = (e.get("data") or {}).get("sensor")
        key = (rule["id"], sid)
        if key in self.held:
            self.held.pop(key).cancel()
        self.held[key] = asyncio.create_task(self._after_hold(rule["id"], e, sid,
                                                              delay if delay is not None else rule["trigger"]["for_minutes"] * 60))

    async def _after_hold(self, rid, e, sid, delay):
        try:
            await asyncio.sleep(delay)
            self.held.pop((rid, sid), None)
            from .. import sensors
            want = e["type"] == "sensor.on"
            if sensors.value(sid) is not want:          # revenu à l'autre état, ou objet injoignable
                return
            rule = get(rid)
            if rule and rule["enabled"] and conditions_ok(rule, e):
                await self.fire(rule, {**e, "ts": int(time.time())})
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Attente de la règle %s", rid)

    async def _clock(self):
        """Déclencheurs horaires (minute par minute) et expiration des décisions."""
        done = set()
        while True:
            try:
                now = datetime.now()
                key = now.strftime("%Y-%m-%d %H:%M")
                for rule in all_rules():
                    tr = rule["trigger"]
                    if rule["enabled"] and tr["type"] == "schedule" and tr["time"] == now.strftime("%H:%M") \
                            and now.weekday() in tr["days"] and (rule["id"], key) not in done:
                        done.add((rule["id"], key))
                        e = {"type": "schedule", "ts": int(time.time()), "data": {"time": tr["time"]}, "device": None}
                        if conditions_ok(rule, e):
                            await self.fire(rule, e)
                if len(done) > 500:
                    done = {x for x in done if x[1] == key}
                await self.expire()
            except Exception:
                log.exception("Horloge des règles")
            await asyncio.sleep(20)

    # ------------------------------------------------------------------ déclenchement
    async def state_of(self, tid, dp):
        """État actuel d'une voie (relevé récent, sinon interrogation de l'objet) ; None si inconnu."""
        from ..home import tuya_store
        d = tuya_store.get(tid)
        if not d:
            return None
        w = (getattr(self.tuya, "watch_state", None) or {}).get(tid) or {}
        fresh = w.get("status") == "watching" or (d.get("dps_at") and time.time() - d["dps_at"] < 180)
        if not fresh and self.tuya:
            try:
                st = await self.tuya.status(tid)
                if st and "dps" in st:
                    return st["dps"].get(str(dp))
            except Exception:
                pass
        return (d.get("dps") or {}).get(str(dp))

    async def already(self, a):
        """Vrai si l'action allumer / éteindre est déjà réalisée (rien à faire)."""
        if a["kind"] != "tuya_set" or not isinstance(a.get("value"), bool):
            return False
        return await self.state_of(a["id"], a["dp"]) == a["value"]

    async def fire(self, rule, e, now=None):
        now = now or time.time()
        ck = (rule["id"], e.get("device") or (e.get("data") or {}).get("person") or "")
        if rule["cooldown"] and now - self.last.get(ck, 0) < rule["cooldown"]:
            return None
        if rule["autonomy"] in ("confirm", "auto"):
            todo = [a for a in rule["actions"] if a["kind"] in EFFECTFUL]
            if todo and all([await self.already(a) for a in todo]):
                return None             # tout est déjà dans l'état voulu : ni commande, ni message
        self.last[ck] = now
        db.run("UPDATE rules SET last_fired=?, fired=fired+1 WHERE id=?", (int(now), rule["id"]))
        ctx = {"type": e["type"], "ts": e.get("ts"), "device": e.get("device"), "data": e.get("data") or {}, "id": e.get("id")}
        acts = rule["actions"]
        effectful = any(a["kind"] in EFFECTFUL for a in acts)
        mode = rule["autonomy"]
        if mode in ("confirm", "auto") and not effectful:
            mode = "notify"                       # une simple alerte n'a rien à confirmer
        status = {"observe": "observed", "notify": "notified", "confirm": "pending", "auto": "running"}[mode]
        did = db.run("INSERT INTO decisions(rule_id, rule_name, ts, status, autonomy, context, actions, expires) VALUES(?,?,?,?,?,?,?,?)",
                     (rule["id"], rule["name"], int(now), status, mode, json.dumps(ctx), json.dumps(acts),
                      int(now + CONFIRM_WINDOW) if mode == "confirm" else None))
        if mode == "auto":
            results, undo = await self.execute(acts, ctx, actor=f"règle {rule['name']}")
            ok = [r in ("ok", "already") for r in results.values()] if results else [True]
            status = "done" if all(ok) else "partial" if any(ok) else "failed"
            db.run("UPDATE decisions SET status=?, results=?, undo=?, expires=?, decided_by=?, decided_at=? WHERE id=?",
                   (status, json.dumps(results), json.dumps(undo) if undo else None,
                    int(now + UNDO_WINDOW) if undo else None, "auto", int(now), did))
        d = get_decision(did)
        events.publish("auto.decision", {"id": did, "rule": rule["name"], "status": d["status"], "mode": mode},
                       "warning" if d["status"] in ("pending", "failed", "partial") else "notice" if mode != "observe" else "info",
                       device=e.get("device"))
        if mode != "observe" and self.notifier:
            await self.notifier.decision(d, rule)
        return d

    async def propose(self, acts, e, name):
        """Proposition venue de l'assistant : décision à confirmer, comme une règle en mode « Demander »."""
        rule = {"id": None, "name": name, "actions": acts, "autonomy": "confirm", "cooldown": 0, "recipients": "admins"}
        return await self.fire(rule, e)

    # ------------------------------------------------------------------ exécution
    async def execute(self, acts, ctx, actor):
        """Renvoie ({index: "ok" | message}, [actions d'annulation])."""
        from ..home import scenes, tuya_store
        results, undo = {}, []
        mac = ctx.get("device")
        for i, a in enumerate(acts):
            k = a["kind"]
            try:
                if k == "notify":
                    continue
                if k in ("block_device", "isolate_device"):
                    if not mac or not registry.get(mac):
                        raise RuntimeError("no device")
                    if self.fb.state != "connected":
                        raise RuntimeError("freebox offline")
                    d = registry.get(mac)
                    name = registry.display_name(d)
                    if k == "block_device":
                        rep = await self._block(mac, name)
                        undo.append({"kind": "unblock_device", "mac": mac, "trust": d["trust"], "name": name})
                        if rep != "ok":
                            raise RuntimeError(rep)
                    else:
                        await blocking.isolate(self.fb, mac)
                        registry.set_flags(mac, isolated=True)
                        events.publish("device.isolated", {"name": name, "by": actor}, "notice", device=mac)
                        undo.append({"kind": "unisolate_device", "mac": mac, "name": name})
                elif k == "tuya_set":
                    if await self.already(a):           # éteindre ce qui est éteint, allumer ce qui est allumé : rien
                        results[str(i)] = "already"
                        continue
                    before = ((tuya_store.get(a["id"]) or {}).get("dps") or {}).get(a["dp"])
                    r = await self.tuya.set(a["id"], a["dp"], a["value"], actor=actor)
                    if r and "Error" in r:
                        raise RuntimeError(r["Error"])
                    if before is not None and before != a["value"]:
                        undo.append({"kind": "tuya_set", "id": a["id"], "dp": a["dp"], "value": before})
                elif k == "scene":
                    s = scenes.get(a["id"])
                    for sa in (s or {}).get("actions", []):
                        if sa["kind"] == "tuya":
                            before = ((tuya_store.get(sa["id"]) or {}).get("dps") or {}).get(sa["dp"])
                            if before is not None and before != sa["value"]:
                                undo.append({"kind": "tuya_set", "id": sa["id"], "dp": sa["dp"], "value": before})
                    r = await scenes.run(a["id"], self.tuya, actor, "rule")
                    if not r.get("ok"):
                        raise RuntimeError("scene partial")
                elif k == "ha_service":
                    from ..home import ha
                    await ha.call(a["entity_id"].split(".")[0], a["service"], {"entity_id": a["entity_id"]})
                elif k == "checkup":
                    if not self.checkup or not self.checkup.start("rule", actor):
                        raise RuntimeError("checkup busy")
                results[str(i)] = "ok"
            except (FreeboxError, RuntimeError, LookupError, OSError) as ex:
                results[str(i)] = str(ex)[:160] or type(ex).__name__
            except Exception as ex:
                log.exception("Action %s", k)
                results[str(i)] = str(ex)[:160] or type(ex).__name__
        return results, undo

    async def _block(self, mac, name):
        rep = {}
        try:
            await blocking.wifi_block(self.fb, mac, f"home-guardian {name}")
            registry.set_flags(mac, wifi_blocked=True)
            rep["wifi"] = "ok"
        except FreeboxError as e:
            rep["wifi"] = str(e)
        try:
            await blocking.isolate(self.fb, mac)
            registry.set_flags(mac, isolated=True)
            rep["internet"] = "ok"
        except FreeboxError as e:
            rep["internet"] = str(e)
        registry.set_trust(mac, "blocked")
        events.publish("device.blocked", {"name": name, **rep}, "warning", device=mac)
        return "ok" if "ok" in rep.values() else "; ".join(rep.values())

    async def _undo(self, steps, actor):
        out = []
        for u in reversed(steps):
            try:
                if u["kind"] == "unblock_device":
                    for fn, flag in ((blocking.wifi_unblock, "wifi_blocked"), (blocking.unisolate, "isolated")):
                        try:
                            await fn(self.fb, u["mac"])
                            registry.set_flags(u["mac"], **{flag: False})
                        except FreeboxError:
                            pass
                    registry.set_trust(u["mac"], u.get("trust") or "unknown")
                    events.publish("device.unblocked", {"name": u.get("name")}, "notice", device=u["mac"])
                elif u["kind"] == "unisolate_device":
                    await blocking.unisolate(self.fb, u["mac"])
                    registry.set_flags(u["mac"], isolated=False)
                    events.publish("device.unisolated", {"name": u.get("name")}, "notice", device=u["mac"])
                elif u["kind"] == "tuya_set":
                    await self.tuya.set(u["id"], u["dp"], u["value"], actor=actor)
                out.append("ok")
            except Exception as e:
                out.append(str(e)[:120])
        return out

    # ------------------------------------------------------------------ décisions
    async def decide(self, did, answer, actor):
        """answer : ok (faire), no (ignorer), undo (annuler). Renvoie la décision mise à jour."""
        d = get_decision(did)
        if not d:
            raise LookupError("not_found")
        now = int(time.time())
        if answer in ("ok", "no"):
            if d["status"] != "pending":
                raise ValueError("decision_closed")
            if d["expires"] and now > d["expires"]:
                db.run("UPDATE decisions SET status='expired' WHERE id=?", (did,))
                raise ValueError("decision_expired")
            if answer == "no":
                db.run("UPDATE decisions SET status='refused', decided_by=?, decided_at=? WHERE id=? AND status='pending'", (actor, now, did))
            else:
                if not db.run("UPDATE decisions SET status='running', decided_by=?, decided_at=? WHERE id=? AND status='pending'", (actor, now, did)):
                    raise ValueError("decision_closed")         # déjà traitée ailleurs (Telegram et appli en même temps)
                results, undo = await self.execute(d["actions"], d["context"], actor=f"{actor} ({d['rule_name']})")
                ok = [r in ("ok", "already") for r in results.values()] or [True]
                st = "done" if all(ok) else "partial" if any(ok) else "failed"
                db.run("UPDATE decisions SET status=?, results=?, undo=?, expires=? WHERE id=?",
                       (st, json.dumps(results), json.dumps(undo) if undo else None, now + UNDO_WINDOW if undo else None, did))
        elif answer == "undo":
            if d["status"] not in ("done", "partial") or not d["undo"]:
                raise ValueError("decision_no_undo")
            if d["expires"] and now > d["expires"]:
                raise ValueError("decision_expired")
            if not db.run("UPDATE decisions SET status='undoing' WHERE id=? AND status IN ('done','partial')", (did,)):
                raise ValueError("decision_closed")
            res = await self._undo(d["undo"], actor)
            db.run("UPDATE decisions SET status='undone', decided_by=?, decided_at=?, results=? WHERE id=?",
                   (actor, now, json.dumps({**(d["results"] or {}), "undo": res}), did))
        else:
            raise ValueError("invalid_value")
        d = get_decision(did)
        events.publish("auto.decision", {"id": did, "rule": d["rule_name"], "status": d["status"], "by": actor}, "notice", device=d["context"].get("device"))
        if self.notifier:
            await self.notifier.decision_update(d)
        return d

    async def expire(self):
        now = int(time.time())
        for d in db.q("SELECT id FROM decisions WHERE status='pending' AND expires<?", (now,)):
            db.run("UPDATE decisions SET status='expired' WHERE id=? AND status='pending'", (d["id"],))
            dd = get_decision(d["id"])
            if self.notifier:
                await self.notifier.decision_update(dd)

    # ------------------------------------------------------------------ simulation
    def simulate(self, rule, days=7, now=None):
        """Rejoue les événements enregistrés : quand la règle se serait-elle déclenchée ?"""
        now = now or time.time()
        start = now - days * 86400
        tr = rule["trigger"]
        hits, last = [], {}
        if tr["type"] == "schedule":
            day = datetime.fromtimestamp(start).replace(hour=0, minute=0, second=0, microsecond=0)
            h, m = map(int, tr["time"].split(":"))
            for i in range(days + 1):
                at = day.timestamp() + i * 86400 + h * 3600 + m * 60
                if start <= at <= now and datetime.fromtimestamp(at).weekday() in tr["days"]:
                    e = {"type": "schedule", "ts": int(at), "data": {}, "device": None}
                    if conditions_ok(rule, e, at, presence.at(at)):
                        hits.append(e)
        else:
            rows = db.q("SELECT * FROM events WHERE type=? AND ts>=? ORDER BY id", (tr["type"], int(start)))
            for r in rows:
                e = {**r, "data": json.loads(r["data"])}
                if not trigger_matches(rule, e) or not conditions_ok(rule, e, e["ts"], presence.at(e["ts"])):
                    continue
                ck = e.get("device") or e["data"].get("person") or ""
                if rule.get("cooldown") and e["ts"] - last.get(ck, 0) < rule["cooldown"]:
                    continue
                last[ck] = e["ts"]
                hits.append(e)
        return hits


def get_decision(did):
    r = db.one("SELECT * FROM decisions WHERE id=?", (did,))
    if r:
        for k in ("context", "actions", "results", "undo"):
            r[k] = json.loads(r[k]) if r[k] else None
    return r


def decisions(limit=100, status=None):
    sql, p = "SELECT id FROM decisions", []
    if status:
        sql += " WHERE status IN (%s)" % ",".join("?" * len(status))
        p += list(status)
    sql += " ORDER BY id DESC LIMIT ?"
    p.append(limit)
    return [get_decision(r["id"]) for r in db.q(sql, p)]


def describe(d, lang):
    """Texte d'une décision : ce qui s'est passé et ce que la règle fait / propose."""
    ctx = d["context"]
    what = i18n.event_text(ctx, lang) if ctx["type"] != "schedule" else i18n.t("auto.trig.schedule_at", lang, time=ctx["data"].get("time", ""))
    acts = [action_text(a, ctx, lang) for a in d["actions"]]
    return what, [a for a in acts if a]
