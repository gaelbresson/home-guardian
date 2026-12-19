import asyncio, json, time
import pytest
from test_auth import H, setup_admin, enable_totp
from test_devices import FakeBox, host


class FakeTG:
    """Remplace les appels à l'API Telegram : enregistre les messages, simule les réponses."""
    def __init__(self, tg):
        self.sent, self.edited, self.answers, self.mid = [], [], [], 100
        tg._call = self.call

    async def call(self, method, token=None, timeout=15, **p):
        if method == "sendMessage":
            self.mid += 1
            self.sent.append(p)
            return {"message_id": self.mid}
        if method == "editMessageText":
            self.edited.append(p)
        if method == "answerCallbackQuery":
            self.answers.append(p)
        if method == "getMe":
            return {"username": "maison_bot"}
        return True


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(client):
    from app import security
    from app.auto import engine
    from app.auto.engine import Engine
    from app.auto.telegram import Telegram
    setup_admin(client); enable_totp(client)
    box = FakeBox(); client.app.state.freebox = box
    tg = Telegram(); fake = FakeTG(tg)
    security.set_secret("telegram_token", "123:ABC")
    eng = Engine(box, client.app.state.tuya, client.app.state.checkup, tg)
    tg.engine = eng
    client.app.state.engine, client.app.state.telegram = eng, tg
    from app import db
    uid = db.one("SELECT id FROM users WHERE username='alice'")["id"]
    db.run("INSERT INTO telegram_chats(user_id, chat_id, tg_name, linked) VALUES(?,?,?,?)", (uid, 555, "Gaël", db.now()))
    return {"eng": eng, "tg": tg, "fake": fake, "box": box, "engine": engine}


def new_device_event(mac="de:ad:00:00:00:09"):
    from app.devices import registry
    from app import events
    registry.sync_inventory([])                       # amorçage fait : les nouveaux appareils sont annoncés
    registry.upsert_host(host(mac, "Inconnu", "192.168.1.99"), True)
    return next(e for e in events.recent(20) if e["type"] == "device.new" and e["device"] == mac)


def test_templates_seeded_once(client):
    from app.auto import engine
    setup_admin(client); enable_totp(client)
    assert engine.seed_templates() == len(engine.TEMPLATES) and engine.seed_templates() == 0
    r = client.get("/api/auto/rules").json()["rules"]
    tpl = {x["template"]: x for x in r}
    assert tpl["new_device"]["enabled"] and tpl["unknown_away"]["autonomy"] == "confirm" and not tpl["unknown_away"]["enabled"]


def test_confirm_via_telegram_then_undo(client, env):
    from app.auto import presence
    from app.devices import registry
    registry.sync_inventory([host("aa:00:00:00:00:01", "iPhone", "192.168.1.30")])
    p = client.post("/api/auto/persons", json={"name": "Gaël", "macs": ["aa:00:00:00:00:01"]}, headers=H).json()
    assert p["home"] is True
    rule = client.post("/api/auto/rules", headers=H, json={
        "name": "Inconnu en mon absence", "trigger": {"type": "device.new"}, "conditions": [{"kind": "nobody_home"}],
        "actions": [{"kind": "block_device"}], "autonomy": "confirm", "cooldown": 0}).json()
    e = new_device_event()
    run(env["eng"].on_event(e))
    assert env["fake"].sent == []                               # quelqu'un est là : condition fausse
    from app import db
    db.run("UPDATE persons SET home=0")
    e = new_device_event("de:ad:00:00:00:10")
    run(env["eng"].on_event(e))
    msg = env["fake"].sent[-1]
    assert msg["chat_id"] == 555 and "Inconnu en mon absence" in msg["text"] and "bloquer" in msg["text"]
    btn = msg["reply_markup"]["inline_keyboard"][0]
    assert btn[0]["callback_data"].endswith(":ok")
    # un inconnu sur Telegram ne peut pas répondre
    run(env["tg"].handle({"callback_query": {"id": "q0", "data": btn[0]["callback_data"], "message": {"chat": {"id": 999}}}}))
    assert env["fake"].answers[-1]["show_alert"] and not env["box"].filters
    run(env["tg"].handle({"callback_query": {"id": "q1", "data": btn[0]["callback_data"], "message": {"chat": {"id": 555}}}}))
    assert env["box"].filters and env["box"].filters[0]["mac"].lower() == "de:ad:00:00:00:10"
    assert registry.get("de:ad:00:00:00:10")["trust"] == "blocked"
    edit = env["fake"].edited[-1]
    assert edit["reply_markup"]["inline_keyboard"][0][0]["callback_data"].endswith(":undo")      # bouton « Annuler »
    # deuxième appui sur « Faire » : déjà traité
    run(env["tg"].handle({"callback_query": {"id": "q2", "data": btn[0]["callback_data"], "message": {"chat": {"id": 555}}}}))
    assert "déjà" in env["fake"].answers[-1]["text"]
    run(env["tg"].handle({"callback_query": {"id": "q3", "data": edit["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "message": {"chat": {"id": 555}}}}))
    assert env["box"].filters == [] and registry.get("de:ad:00:00:00:10")["trust"] == "unknown"
    d = client.get("/api/auto/decisions").json()["decisions"][0]
    assert d["status"] == "undone" and d["decided_by"].startswith("alice")


def test_auto_observe_cooldown_and_expiry(client, env):
    from app.auto import engine
    from app import db
    eng = env["eng"]
    r_auto = engine.save(None, {"name": "Auto", "trigger": {"type": "device.new"}, "actions": [{"kind": "isolate_device"}],
                                "autonomy": "auto", "cooldown": 0}, "t")
    r_obs = engine.save(None, {"name": "Juste noter", "trigger": {"type": "device.new"}, "actions": [{"kind": "notify"}],
                               "autonomy": "observe", "cooldown": 600}, "t")
    e = new_device_event("de:ad:00:00:00:11")
    run(eng.on_event(e))
    ds = {d["rule_name"]: d for d in engine.decisions()}
    assert ds["Auto"]["status"] == "done" and ds["Auto"]["undo"][0]["kind"] == "unisolate_device"
    assert env["box"].nc[1]["macs"] == ["de:ad:00:00:00:11"]
    assert ds["Juste noter"]["status"] == "observed"
    assert len(env["fake"].sent) == 1 and "Auto" in env["fake"].sent[0]["text"]       # le mode « journal » n'envoie rien
    run(eng.on_event(e))
    assert len([d for d in engine.decisions() if d["rule_name"] == "Juste noter"]) == 1   # délai entre deux déclenchements
    # confirmation sans réponse : expire et le message est mis à jour
    r_c = engine.save(None, {"name": "À confirmer", "trigger": {"type": "device.new"}, "actions": [{"kind": "block_device"}],
                             "autonomy": "confirm", "cooldown": 0}, "t")
    engine.patch(r_auto["id"], enabled=False)
    run(eng.on_event(new_device_event("de:ad:00:00:00:12")))
    pend = engine.decisions(5, ("pending",))[0]
    db.run("UPDATE decisions SET expires=? WHERE id=?", (db.now() - 1, pend["id"]))
    async def exp():
        await eng.expire()
    run(exp())
    assert engine.get_decision(pend["id"])["status"] == "expired"
    assert "Expiré" in env["fake"].edited[-1]["text"]
    with pytest.raises(ValueError):
        run(eng.decide(pend["id"], "ok", "alice"))


def test_decide_from_app_needs_sudo_and_admin(client, env):
    from app.auto import engine
    engine.save(None, {"name": "C", "trigger": {"type": "device.new"}, "actions": [{"kind": "block_device"}], "autonomy": "confirm", "cooldown": 0}, "t")
    run(env["eng"].on_event(new_device_event("de:ad:00:00:00:13")))
    did = engine.decisions(5, ("pending",))[0]["id"]
    assert client.get("/api/auto/decisions?status=pending").json()["pending"] == 1
    r = client.post(f"/api/auto/decisions/{did}", json={"answer": "no"}, headers=H).json()
    assert r["status"] == "refused" and not env["box"].filters
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        assert m.get("/api/auto/decisions").status_code == 403
        assert m.post("/api/auto/rules", json={"name": "x", "trigger": {"type": "device.new"}, "actions": [{"kind": "notify"}]}, headers=H).status_code == 403
        assert m.get("/api/auto/presence").status_code == 200


def test_validation(client, env):
    bad = [
        {"name": "x", "trigger": {"type": "presence.empty"}, "actions": [{"kind": "block_device"}]},      # pas d'appareil
        {"name": "x", "trigger": {"type": "rm"}, "actions": [{"kind": "notify"}]},
        {"name": "x", "trigger": {"type": "schedule", "time": "25:00"}, "actions": [{"kind": "notify"}]},
        {"name": "x", "trigger": {"type": "device.new"}, "actions": []},
        {"name": "x", "trigger": {"type": "device.new"}, "actions": [{"kind": "ha_service", "entity_id": "light.a", "service": "reload"}]},
    ]
    for b in bad:
        r = client.post("/api/auto/rules", json=b, headers=H)
        assert r.status_code == 400, (b, r.text)


def test_simulation_with_past_presence(client, env):
    from app import db
    from app.auto import presence
    from app.devices import registry
    registry.sync_inventory([host("aa:00:00:00:00:02", "Tel", "192.168.1.31")])
    p = presence.save(None, "Bob", ["aa:00:00:00:00:02"])
    now = db.now()
    db.run("INSERT INTO presence_log(person, ts, home) VALUES(?,?,?)", (p["id"], now - 5 * 86400, 1))
    db.run("INSERT INTO presence_log(person, ts, home) VALUES(?,?,?)", (p["id"], now - 3 * 86400, 0))
    db.run("UPDATE persons SET home=0 WHERE id=?", (p["id"],))
    for days in (4, 2, 1):
        db.run("INSERT INTO events(ts, type, severity, device, data) VALUES(?,?,?,?,?)",
               (now - days * 86400, "device.new", "warning", f"de:ad:00:00:01:0{days}", json.dumps({"name": f"Inconnu {days}"})))
    body = {"rule": {"name": "s", "trigger": {"type": "device.new"}, "conditions": [{"kind": "nobody_home"}],
                     "actions": [{"kind": "block_device"}], "autonomy": "confirm", "cooldown": 0}, "days": 7}
    r = client.post("/api/auto/simulate", json=body, headers=H).json()
    assert r["count"] == 2 and r["hits"][0]["text"].startswith("Nouvel appareil")      # le 4e jour, Bob était là
    body["rule"]["trigger"] = {"type": "schedule", "time": "08:00", "days": [0, 1, 2, 3, 4, 5, 6]}
    body["rule"]["conditions"], body["rule"]["actions"] = [], [{"kind": "checkup"}]
    r = client.post("/api/auto/simulate", json=body, headers=H).json()
    assert 6 <= r["count"] <= 8 and "08:00" in r["hits"][0]["text"]


def test_presence_grace_and_events(client):
    from app import db, events
    from app.auto import presence
    from app.devices import registry
    setup_admin(client)
    registry.sync_inventory([host("aa:00:00:00:00:03", "Tel A", "192.168.1.32"), host("aa:00:00:00:00:04", "Tel B", "192.168.1.33")])
    a = presence.save(None, "A", ["aa:00:00:00:00:03"]); b = presence.save(None, "B", ["aa:00:00:00:00:04"])
    now = db.now()
    presence.evaluate(now)
    assert presence.get(a["id"])["home"] and presence.any_home()
    db.run("UPDATE devices SET active=0, last_seen=? WHERE mac IN ('aa:00:00:00:00:03','aa:00:00:00:00:04')", (now,))
    presence.evaluate(now + 300)
    assert presence.get(a["id"])["home"]                       # téléphone en veille : encore là
    presence.evaluate(now + presence.AWAY_AFTER + 60)
    assert not presence.get(a["id"])["home"] and presence.any_home() is False
    types = [e["type"] for e in events.recent(10)]
    assert types.count("presence.leave") == 2 and "presence.empty" in types
    db.run("UPDATE devices SET active=1 WHERE mac='aa:00:00:00:00:04'")
    presence.evaluate(now + presence.AWAY_AFTER + 120)
    e = events.recent(1)[0]
    assert e["type"] == "presence.first" and e["data"]["name"] == "B"


def test_habits_unusual_hour(client):
    from app import db, events
    from app.auto import habits
    from app.devices import registry
    registry.sync_inventory([host("aa:00:00:00:00:05", "Console", "192.168.1.40")])
    db.run("UPDATE devices SET first_seen=? WHERE mac='aa:00:00:00:00:05'", (db.now() - 30 * 86400,))
    t3 = time.mktime(time.localtime()[:3] + (3, 10, 0, 0, 0, -1))
    db.run("UPDATE devices SET active=0 WHERE mac='aa:00:00:00:00:05'")
    weekend = time.localtime(t3).tm_wday >= 5
    days = [i for i in range(1, 200) if (time.localtime(t3 - i * 86400).tm_wday >= 5) == weekend][:30]
    for i in days:                                             # 30 relevés à 3 h, même type de jour : jamais connectée
        habits.sample(t3 - i * 86400)
    db.set_setting("habits_since", int(t3 - (days[-1] + 1) * 86400))
    db.run("UPDATE devices SET active=1 WHERE mac='aa:00:00:00:00:05'")
    active = habits.sample(t3)
    out = habits.check_unusual(active, t3)
    assert [d["mac"] for d in out] == ["aa:00:00:00:00:05"]
    e = events.recent(1)[0]
    assert e["type"] == "device.unusual" and e["data"]["hour"] == 3
    assert habits.check_unusual(active, t3 + 60) == []          # une seule alerte
    prof = client.get("/api/auto/habits/aa:00:00:00:00:05").json() if False else habits.profile("aa:00:00:00:00:05")
    assert prof["learned"] and prof["weekday" if time.localtime(t3).tm_wday < 5 else "weekend"][3] is not None


def test_telegram_link_and_commands(client, env):
    from app import db
    tg, fake = env["tg"], env["fake"]
    db.run("DELETE FROM telegram_chats")
    r = client.post("/api/auto/telegram/link", headers=H).json()
    code = r["code"]
    run(tg.handle({"message": {"chat": {"id": 777, "type": "private"}, "text": "/etat", "from": {}}}))
    assert "liée à aucun compte" in fake.sent[-1]["text"]
    run(tg.handle({"message": {"chat": {"id": 777, "type": "group"}, "text": f"/start {code}", "from": {}}}))
    assert db.one("SELECT * FROM telegram_chats") is None       # les groupes sont ignorés
    run(tg.handle({"message": {"chat": {"id": 777, "type": "private"}, "text": f"/start {code}", "from": {"first_name": "Gaël"}}}))
    assert db.one("SELECT chat_id FROM telegram_chats")["chat_id"] == 777 and "alice" in fake.sent[-1]["text"]
    run(tg.handle({"message": {"chat": {"id": 888, "type": "private"}, "text": f"/start {code}", "from": {}}}))
    assert "expiré" in fake.sent[-1]["text"]                    # code à usage unique
    run(tg.handle({"message": {"chat": {"id": 777, "type": "private"}, "text": "/etat", "from": {}}}))
    assert "appareils connectés" in fake.sent[-1]["text"]
    me = client.get("/api/auto/telegram").json()
    assert me["me"]["tg_name"] == "Gaël" and me["configured"]
    assert client.put("/api/auto/telegram/me", json={"level": "important"}, headers=H).json()["level"] == "important"
    assert client.post("/api/auto/telegram/test", headers=H).json()["ok"]


def test_sensor_trigger_held_for_minutes(client, monkeypatch):
    import asyncio
    from app import db, sensors
    from app.auto import engine
    setup_admin(client)
    rule = engine.save(None, {"name": "Éteindre après absence", "trigger": {"type": "sensor.off", "for_minutes": 3},
                              "conditions": [], "actions": [{"kind": "notify", "text": "x"}], "autonomy": "notify", "cooldown": 0}, "t")
    assert rule["trigger"]["for_minutes"] == 3
    try:
        engine.save(None, {"name": "x", "trigger": {"type": "presence.empty", "for_minutes": 3}, "actions": [{"kind": "notify"}]}, "t")
        assert False
    except ValueError:
        pass
    state = {"v": False}
    monkeypatch.setattr(sensors, "value", lambda sid: state["v"])
    eng = engine.Engine(None)
    fired = []
    async def fake_fire(r, e, now=None): fired.append(r["name"])
    eng.fire = fake_fire
    off = {"type": "sensor.off", "ts": db.now(), "data": {"sensor": "aa/presence"}}
    on = {"type": "sensor.on", "ts": db.now(), "data": {"sensor": "aa/presence"}}

    async def scenario():
        orig = eng._hold
        eng._hold = lambda r, e, delay=None: orig(r, e, 0.2)       # 3 min → 0,2 s pour l'essai
        await eng.on_event(off)
        assert fired == [] and len(eng.held) == 1                  # rien tout de suite
        await asyncio.sleep(0.1)
        state["v"] = True; await eng.on_event(on)                  # présence revenue : attente annulée
        await asyncio.sleep(0.3)
        assert fired == [] and not eng.held
        state["v"] = False; await eng.on_event(off)
        await asyncio.sleep(0.3)
        assert fired == ["Éteindre après absence"]
    asyncio.run(scenario())


def test_presence_away_delay_setting(client):
    from app import db
    from app.auto import presence
    from app.devices import registry
    setup_admin(client); enable_totp(client)
    registry.sync_inventory([host("aa:00:00:00:00:07", "Tel C", "192.168.1.37")])
    c = presence.save(None, "C", ["aa:00:00:00:00:07"])
    assert client.get("/api/auto/presence", headers=H).json()["away_minutes"] == 15
    assert client.put("/api/auto/presence/settings", json={"minutes": 1}, headers=H).status_code == 422
    assert client.put("/api/auto/presence/settings", json={"minutes": 5}, headers=H).json()["away_minutes"] == 5
    now = db.now()
    presence.evaluate(now)
    db.run("UPDATE devices SET active=0, last_seen=? WHERE mac='aa:00:00:00:00:07'", (now,))
    presence._seen.clear()
    presence.evaluate(now + 4 * 60)
    assert presence.get(c["id"])["home"]
    presence.evaluate(now + 6 * 60)
    assert not presence.get(c["id"])["home"]


def test_presence_history_window_and_state_before(client):
    from app import db
    setup_admin(client); enable_totp(client)
    now = db.now()
    db.run("INSERT INTO persons(id, name, macs, home, created) VALUES('px','X',?,1,?)", ('["aa:00:00:00:00:09"]', now))
    for ts, home in ((now - 40 * 86400, 1), (now - 10 * 86400, 0), (now - 9 * 86400, 1), (now - 3600, 0)):
        db.run("INSERT INTO presence_log(person, ts, home) VALUES('px',?,?)", (ts, home))
    r = client.get(f"/api/auto/presence/history?start={now - 9 * 86400 - 600}&end={now - 7200}", headers=H).json()
    assert [x["home"] for x in r["log"]] == [1] and r["before"] == {"px": False}
    r = client.get(f"/api/auto/presence/history?start={now - 60 * 86400}", headers=H).json()
    assert r["start"] >= now - 31 * 86400 and len(r["log"]) == 3 and r["before"] == {"px": True}
    assert client.get(f"/api/auto/presence/history?start={now}&end={now - 10}", headers=H).status_code == 400


def test_switch_actions_only_when_needed(client):
    import asyncio, json
    from app import db
    from app.auto import engine
    from app.home import tuya_store
    setup_admin(client)
    tuya_store.load_keys([{"id": "lampX", "name": "Lampe X", "key": "0123456789abcdef", "category": "dj",
                           "mapping": {"1": {"code": "switch_1", "type": "Boolean", "values": {}}}}])

    class T:
        watch_state = {}
        def __init__(self): self.cmds = []
        async def status(self, tid): return {"dps": tuya_store.get(tid)["dps"]}
        async def set(self, tid, dp, value, actor="x"):
            self.cmds.append((dp, value)); tuya_store.merge_dps(tid, {dp: value}); return {"ok": True}

    tu = T()
    eng = engine.Engine(None, tu)
    rule = engine.save(None, {"name": "Éteindre la lampe", "trigger": {"type": "presence.empty"}, "conditions": [],
                              "actions": [{"kind": "tuya_set", "id": "lampX", "dp": "1", "value": False}],
                              "autonomy": "auto", "cooldown": 0}, "t")
    ev = {"type": "presence.empty", "ts": db.now(), "data": {}}
    tuya_store.merge_dps("lampX", {"1": False})                    # déjà éteinte : rien du tout
    assert asyncio.run(eng.fire(rule, ev)) is None and tu.cmds == []
    assert db.one("SELECT COUNT(*) AS n FROM decisions")["n"] == 0
    tuya_store.merge_dps("lampX", {"1": True})                     # allumée : on l'éteint
    d = asyncio.run(eng.fire(rule, ev))
    assert d["status"] == "done" and tu.cmds == [("1", False)]
    # plusieurs actions dont une déjà faite : seule l'autre part, la décision reste « faite »
    tuya_store.merge_dps("lampX", {"1": False})
    res, undo = asyncio.run(eng.execute([{"kind": "tuya_set", "id": "lampX", "dp": "1", "value": False},
                                         {"kind": "tuya_set", "id": "lampX", "dp": "1", "value": True}], {}, "t"))
    assert res == {"0": "already", "1": "ok"} and tu.cmds[-1] == ("1", True)
