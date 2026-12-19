import asyncio, json, random, time
from datetime import datetime
import httpx
from test_auth import H, setup_admin, enable_totp
from test_assistant import ai  # noqa: F401  (fixture)

METER = {"1": {"code": "switch_1", "type": "Boolean", "values": {}},
         "19": {"code": "cur_power", "type": "Integer", "values": {"unit": "W", "scale": 1}}}
LIGHT = {"1": {"code": "switch_1", "type": "Boolean", "values": {}}}


def add(tid, name, mapping, category="cz", dps=None, mac=None):
    from app import db
    from app.home import tuya_store as store
    store.load_keys([{"id": tid, "name": name, "key": "0123456789abcdef", "category": category, "mapping": mapping}])
    db.run("UPDATE tuya_devices SET dps=?, dps_at=?, online=1, checks=1, mac=? WHERE id=?",
           (json.dumps(dps or {}), db.now(), mac, tid))


def set_dps(tid, dps):
    from app import db
    db.run("UPDATE tuya_devices SET dps=?, dps_at=? WHERE id=?", (json.dumps(dps), db.now(), tid))


# ------------------------------------------------------------------ consommation
def test_energy_integration_cost_and_alerts(client, monkeypatch):
    setup_admin(client); enable_totp(client)
    from app import db
    from app.home import energy
    from app.auto import presence
    add("plugA", "Congélateur", METER, dps={"1": True, "19": 1000})          # 100,0 W
    add("lamp1", "Lampe", LIGHT, "dj", {"1": True})
    assert [d["id"] for d in energy.meters()] == ["plugA"] and energy.watts(energy.meters()[0]) == 100.0
    e = energy.Energy()
    t0 = time.time() - 1800
    for i in range(31):                                   # 30 minutes à 100 W = 50 Wh
        e.tick(t0 + i * 60)
    wh = db.one("SELECT SUM(wh) AS w FROM energy_hourly")["w"]
    assert abs(wh - 50) < 0.01
    r = client.put("/api/energy/settings", json={"price": 0.25, "alerts": {
        "plugA": {"idle": {"enabled": True, "watts": 5, "minutes": 10}, "away_on": {"enabled": True, "watts": 50, "minutes": 5}},
        "inconnu": {"idle": {"enabled": True}}}}, headers=H).json()
    dev = r["devices"][0]
    assert r["price"] == 0.25 and abs(dev["today_kwh"] - 0.05) < 0.001 or abs(dev["week_kwh"] - 0.05) < 0.001
    assert set(r["devices"][0]["alerts"]) == {"idle", "away_on"} and "inconnu" not in energy.settings()["alerts"]
    # personne à la maison, 100 W pendant 6 min → « allumé sans personne », une seule fois
    monkeypatch.setattr(presence, "any_home", lambda: False)
    t1 = time.time()
    for i in range(8):
        e.tick(t1 + i * 60)
    assert db.one("SELECT COUNT(*) AS n FROM events WHERE type='energy.away_on'")["n"] == 1
    # allumé mais plus rien ne consomme pendant 10 min → « ne consomme plus »
    set_dps("plugA", {"1": True, "19": 3})
    for i in range(12):
        e.tick(t1 + 600 + i * 60)
    ev = db.one("SELECT data FROM events WHERE type='energy.idle'")
    assert ev and json.loads(ev["data"])["watts"] == 0.3
    from app.auto import i18n
    assert "ne consomme plus" in i18n.event_text({"type": "energy.idle", "data": json.loads(ev["data"])}, "fr")
    assert client.get("/api/energy", headers=H).json()["devices"][0]["name"] == "Congélateur"


# ------------------------------------------------------------------ mode vacances
class FakeTuya:
    def __init__(self): self.cmds = []
    async def set(self, tid, dp, value, actor="system"):
        self.cmds.append((tid, dp, value, actor)); return {"ok": True}


def test_vacation_learns_habits_and_plans(client):
    setup_admin(client)
    from app import db, events
    from app.home import vacation
    add("lamp1", "Salon", LIGHT, "dj", {"1": False}, mac="aa:bb:cc:00:00:01")
    day0 = vacation._midnight(time.time())
    # 21 jours : allumée chaque soir de 20 h à 22 h
    for i in range(1, 22):
        d = day0 - i * 86400
        for ts, on in ((d + 20 * 3600 + 120, True), (d + 22 * 3600 - 60, False)):
            db.run("INSERT INTO events(ts, type, severity, device, data) VALUES(?,?,?,?,?)",
                   (ts, "home.switch", "info", "aa:bb:cc:00:00:01", json.dumps({"dp": "1", "on": on, "by": "device"})))
    prof, days = vacation.learn("lamp1:1", day0)
    assert days >= 4
    we = vacation._weekend(day0 - 86400)
    assert prof[we][41] > 0.9 and prof[we][30] == 0          # 20h30 allumée, 15 h éteinte
    plan = vacation.plan_day(["lamp1:1"], day0, random.Random(3))["lamp1:1"]
    assert len(plan) == 1
    a, b = plan[0]
    assert day0 + 19 * 3600 + 30 * 60 <= a <= day0 + 20 * 3600 + 30 * 60 and day0 + 21 * 3600 + 30 * 60 <= b <= day0 + 22 * 3600 + 30 * 60
    # sans historique : programme de soirée tiré au sort (ou rien)
    add("lamp2", "Chambre", LIGHT, "dj", {"1": False}, mac="aa:bb:cc:00:00:02")
    p2 = vacation.plan_day(["lamp2:1"], day0, random.Random(1))["lamp2:1"]
    assert all(day0 + 18 * 3600 <= a < b <= day0 + 24 * 3600 for a, b in p2)


def test_vacation_runs_plan_and_auto_on_off(client, monkeypatch):
    setup_admin(client); enable_totp(client)
    from app import db
    from app.auto import presence
    from app.home import vacation
    add("lamp1", "Salon", LIGHT, "dj", {"1": False})
    tu = FakeTuya()
    v = vacation.Vacation(tu)
    assert vacation.settings()["lights"] == ["lamp1:1"]               # lumières choisies par défaut
    # personne depuis 25 h → activation automatique
    monkeypatch.setattr(presence, "any_home", lambda: False)
    db.set_setting("vacation_empty_since", db.now() - 25 * 3600)
    day0 = vacation._midnight(time.time())
    monkeypatch.setattr(vacation, "plan_day", lambda keys, d0, rnd=None: {"lamp1:1": [(d0 + 20 * 3600, d0 + 21 * 3600)]})
    asyncio.run(v.tick(day0 + 19 * 3600))
    st = vacation.settings()
    assert st["active"] and st["trigger"] == "auto" and tu.cmds == []        # avant 20 h : rien, pas d'extinction forcée
    asyncio.run(v.tick(day0 + 20 * 3600 + 60))
    asyncio.run(v.tick(day0 + 20 * 3600 + 120))
    asyncio.run(v.tick(day0 + 21 * 3600 + 60))
    assert tu.cmds == [("lamp1", "1", True, "vacation"), ("lamp1", "1", False, "vacation")]
    assert v.view()["switches"] == 2
    # le premier qui rentre arrête le mode vacances
    asyncio.run(v.on_presence({"type": "presence.first", "ts": db.now(), "data": {"name": "Alice"}}))
    assert not vacation.settings()["active"]
    off = json.loads(db.one("SELECT data FROM events WHERE type='vacation.off'")["data"])
    assert off["trigger"] == "return" and off["switches"] == 2
    # bouton de l'appli (membre autorisé), réglages réservés aux administrateurs
    r = client.post("/api/vacation", json={"active": True}, headers=H).json()
    assert r["active"] and r["trigger"] == "manual"
    r = client.put("/api/vacation/settings", json={"lights": ["lamp1:1", "bidon:1"], "auto_hours": 48}, headers=H).json()
    assert r["lights"] == ["lamp1:1"] and r["auto_hours"] == 48


def test_vacation_daily_report(client):
    setup_admin(client)
    from app import db
    from app.home import vacation
    sent = []

    class TG:
        def recipients(self, who, important=False): return [{"chat_id": 1, "lang": "fr"}]
        async def send(self, cid, text, buttons=None): sent.append(text)

    v = vacation.Vacation(FakeTuya(), TG())
    v.activate("alice")
    s = db.get_setting("vacation"); s["since"] = db.now() - 2 * 86400; db.set_setting("vacation", s)
    now = datetime.now().replace(hour=20, minute=5).timestamp()
    assert asyncio.run(v.maybe_report(now)) and "jour 3" in sent[0] and "Tout est calme" in sent[0]
    assert not asyncio.run(v.maybe_report(now + 60))                    # une fois par jour


# ------------------------------------------------------------------ Alexa : présence
def test_alexa_presence_sensors_and_grant(client, monkeypatch):
    setup_admin(client); enable_totp(client)
    from app import db, security
    from app.alexa import gateway, smarthome
    db.run("INSERT INTO persons(id, name, macs, home, created) VALUES('p1','Gaël','[\"aa:00:00:00:00:01\"]',1,?)", (db.now(),))
    assert gateway.discovery() == []                                     # désactivé par défaut
    r = client.put("/api/alexa/presence", json={"enabled": True}, headers=H).json()
    assert [s["id"] for s in r["sensors"]] == ["hg-presence", "hg-presence-p1"] and r["sensors"][0]["detected"]
    assert client.put("/api/alexa/presence/client", json={"client_id": "x", "client_secret": "y"}, headers=H).status_code == 400
    client.put("/api/alexa/presence/client", json={"client_id": "amzn1.application-oa2-client.abc", "client_secret": "s3cr3t"}, headers=H)
    calls = []

    def lwa(req):
        calls.append((str(req.url), req.content.decode()))
        if "o2/token" in str(req.url):
            return httpx.Response(200, json={"access_token": "Atza|acc", "refresh_token": "Atzr|ref", "expires_in": 3600})
        return httpx.Response(202)
    http = httpx.AsyncClient(transport=httpx.MockTransport(lwa))
    asyncio.run(gateway.accept_grant("code-123", http))
    assert "grant_type=authorization_code" in calls[0][1] and "code=code-123" in calls[0][1] and "client_secret=s3cr3t" in calls[0][1]
    assert gateway.state()["granted"] and security.get_secret("alexa_gw_refresh") == "Atzr|ref"
    http = httpx.AsyncClient(transport=httpx.MockTransport(lwa))
    assert asyncio.run(gateway.report("hg-presence", False, http))
    ev = json.loads(calls[-1][1])["event"]
    assert ev["header"]["name"] == "ChangeReport" and ev["endpoint"]["endpointId"] == "hg-presence"
    assert ev["payload"]["change"]["properties"][0]["value"] == "NOT_DETECTED" and calls[-1][0] == gateway.EVENTS_URL
    eps = [e["endpointId"] for e in smarthome.discover()]
    assert "hg-presence" in eps and "hg-presence-p1" in eps


# ------------------------------------------------------------------ assistant sur Telegram
def test_md_to_tg():
    from app.auto.telegram import md_to_tg
    assert md_to_tg("## Bilan\n- **2** appareils <inconnus>\n`x`") == "<b>Bilan</b>\n• <b>2</b> appareils &lt;inconnus&gt;\n<code>x</code>"


def test_telegram_free_text_goes_to_assistant(client, ai):
    from app import db, security
    tg = client.app.state.telegram
    security.set_secret("telegram_token", "123:abc")
    uid = db.one("SELECT id FROM users")["id"]
    db.run("INSERT INTO telegram_chats(user_id, chat_id, tg_name, level, linked) VALUES(?,?,?,?,?)", (uid, 42, "Gaël", "all", db.now()))
    out = []

    async def fake_call(method, token=None, timeout=15, **params):
        out.append((method, params)); return {"message_id": 1}
    tg._call = fake_call

    async def go():
        await tg.handle({"message": {"chat": {"id": 42, "type": "private"}, "text": "Qui est à la maison ?"}})
        for _ in range(200):
            await asyncio.sleep(0.05)
            if not tg.asking and any(m == "sendMessage" for m, _ in out):
                break
    asyncio.run(go())
    texts = [p["text"] for m, p in out if m == "sendMessage"]
    assert texts and texts[-1].startswith("Tout va bien")
    assert any(m == "sendChatAction" for m, _ in out)
    call = ai["calls"]()[0]
    assert call["prompt"].endswith("Qui est à la maison ?") and "Telegram" in call["prompt"]
    chat = db.one("SELECT * FROM ai_chats")
    assert chat["title"].startswith("Telegram") and db.one("SELECT COUNT(*) AS n FROM ai_messages")["n"] == 2
    # désactivé : simple aide
    db.set_setting("telegram_assistant", {"enabled": False}); out.clear()
    asyncio.run(tg.handle({"message": {"chat": {"id": 42, "type": "private"}, "text": "Bonjour"}}))
    assert "Commandes" in out[0][1]["text"] and len(ai["calls"]()) == 1
