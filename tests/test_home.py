import asyncio, json, time
import pytest
from fake_tuya import FakeTuya
from test_auth import H, setup_admin, enable_totp
from test_devices import FakeBox, host

KEY = "0123456789abcdef"
MAPPING = {"1": {"code": "switch_1", "type": "Boolean", "values": {}}, "2": {"code": "switch_2", "type": "Boolean", "values": {}},
           "9": {"code": "countdown_1", "type": "Integer", "values": {"min": 0, "max": 86400}},
           "10": {"code": "countdown_2", "type": "Integer", "values": {"min": 0, "max": 86400}}}

def make(dev_id, name):
    from app.home import tuya, tuya_store as store
    f = FakeTuya(dev_id, KEY)
    store.load_keys([{"id": dev_id, "name": name, "key": KEY, "category": "kg", "mapping": MAPPING}])
    store.bind(dev_id, None, "127.0.0.1", "3.3")
    tuya.PORTS[dev_id] = f.port
    return f

def wait(cond, t=6):
    end = time.time() + t
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)
    return False

def test_store_keys_encrypted_and_points(client):
    from app import db
    from app.home import tuya_store as store
    store.load_keys([{"id": "bf00000000000000000a", "name": "Double", "key": "secretkey1234567", "mapping": MAPPING}])
    d = store.get("bf00000000000000000a")
    assert "secretkey" not in json.dumps(db.q("SELECT key_enc FROM tuya_devices")) and store.key(d) == "secretkey1234567"
    assert store.switch_points(d) == {"1": "switch_1", "2": "switch_2"}
    assert store.auto_off_pairs(d) == {"1": "9", "2": "10"}
    with pytest.raises(ValueError):
        store.set_auto_off("bf00000000000000000a", {"1": 0})
    store.load_keys([{"id": "bf00000000000000000b", "name": "B", "key": "k" * 16, "mapping": MAPPING},
                     {"id": "bf00000000000000000c", "name": "C", "key": "k" * 16, "mapping": MAPPING}])
    store.add_link("bf00000000000000000a", "1", "bf00000000000000000b", "1")
    store.add_link("bf00000000000000000b", "1", "bf00000000000000000c", "2")
    assert store.link_peers("bf00000000000000000a", "1") == {("bf00000000000000000b", "1"), ("bf00000000000000000c", "2")}
    with pytest.raises(ValueError):
        store.add_link("bf00000000000000000a", "1", "bf00000000000000000a", "1")

@pytest.mark.asyncio
async def test_status_set_and_event(client):
    from app import events
    from app.home.tuya import TuyaManager
    f = make("bf11111111111111111a", "Prise salon")
    m = TuyaManager()
    st = await m.status("bf11111111111111111a")
    assert st["dps"]["1"] is False
    r = await m.set("bf11111111111111111a", "1", True, actor="alice")
    assert "Error" not in r and f.dps["1"] is True
    e = events.recent(1)[0]
    assert e["type"] == "home.switch" and e["data"]["on"] is True and e["data"]["name"] == "Prise salon"
    f.close(); m.pool.shutdown(wait=False)

def test_links_and_auto_off_with_wall_button(client):
    from app.home import tuya_store as store
    from app.home.tuya import TuyaManager
    a, b = make("bf22222222222222222a", "Couloir bas"), make("bf22222222222222222b", "Couloir haut")
    store.add_link("bf22222222222222222a", "1", "bf22222222222222222b", "1")
    store.set_auto_off("bf22222222222222222b", {"2": 120})
    m = TuyaManager()
    m.watch_sync()
    assert wait(lambda: all((m.watch_state.get(t) or {}).get("status") == "watching" for t in ("bf22222222222222222a", "bf22222222222222222b")))
    time.sleep(0.3)
    a.push({"1": True})                       # bouton mural sur A
    assert wait(lambda: {"1": True} in b.commands), b.commands     # B suit
    time.sleep(1.5)
    assert a.commands == [], a.commands       # pas de boucle : l'écho de B ne revient pas sur A
    b.push({"2": True})                       # voie 2 de B allumée : auto-off lance sa minuterie
    assert wait(lambda: {"10": 120} in b.commands), b.commands
    b.push({"1": False})                      # extinction depuis B : A suit
    assert wait(lambda: {"1": False} in a.commands), a.commands
    for t in list(m.watch_state): m.watch_state.pop(t)["thread"] = None
    a.close(); b.close(); m.pool.shutdown(wait=False)

def test_health_offline_event(client):
    from app import db, events
    from app.home import tuya_store as store
    from app.home.tuya import TuyaManager
    f = make("bf33333333333333333a", "Lampe")
    m = TuyaManager()
    m.health_round()
    assert store.get("bf33333333333333333a")["online"] is True
    f.close(); time.sleep(0.2)
    m.health_round()                                          # interrupteur : pas de nouveau contrôle avant 5 min
    assert db.one("SELECT COUNT(*) AS n FROM tuya_latency")["n"] == 1
    db.run("UPDATE tuya_devices SET last_ok=? WHERE id=?", (db.now() - 1000, "bf33333333333333333a"))
    m.health_round(time.time() + 301)
    assert store.get("bf33333333333333333a")["online"] is False
    e = events.recent(1)[0]
    assert e["type"] == "home.offline" and e["severity"] == "warning"
    rows = db.q("SELECT ms, ok FROM tuya_latency ORDER BY ts, rowid")
    assert rows[0]["ok"] == 1 and rows[0]["ms"] > 0 and rows[1] == {"ms": None, "ok": 0}
    s = store.latency_summary(7)["devices"][0]
    assert s["name"] == "Lampe" and s["checks"] == 2 and s["median_24h"] == rows[0]["ms"] and s["last"]["ok"] is False
    m.pool.shutdown(wait=False)

def test_discover_by_id_suffix(client):
    from app.devices import registry
    from app.home import tuya_store as store
    from app.home.tuya import TuyaManager
    registry.sync_inventory([host("2c:f4:32:e4:11:92", "ESP_E41192", "192.168.1.110")])
    store.load_keys([{"id": "367006152cf432e41192", "name": "Néon", "key": KEY, "mapping": MAPPING}])
    m = TuyaManager()
    m.pool.map = lambda fn, it: []            # pas de sondage réseau réel
    m.discover()
    d = store.get("367006152cf432e41192")
    assert d["mac"] == "2c:f4:32:e4:11:92" and d["ip"] == "192.168.1.110"

def test_api_roles_scenes_tiles_cloud(client):
    from app.home import tuya_store as store
    setup_admin(client); enable_totp(client)
    f = make("bf44444444444444444a", "Prise bureau")
    r = client.get("/api/home/tuya").json()
    assert r["devices"][0]["name"] == "Prise bureau" and r["devices"][0]["switches"] == {"1": "switch_1", "2": "switch_2"}
    assert client.post("/api/home/tuya/bf44444444444444444a", json={"dp": "1", "value": True}, headers=H).json()["ok"]
    assert f.dps["1"] is True
    assert client.post("/api/home/tuya/bf44444444444444444a", json={"dp": "99", "value": True}, headers=H).status_code == 400
    client.app.state.tuya.pool.map = lambda fn, it: []          # pas de sondage réseau réel
    r = client.post("/api/home/tuya/discover", headers=H)
    assert r.status_code == 200 and r.json()["running"], r.text
    from app import events as ev
    assert wait(lambda: any(e["type"] == "home.discovered" for e in ev.recent(10)))
    assert client.put("/api/home/tuya/bf44444444444444444a/auto_off", json={"auto_off": {"1": 60}}, headers=H).json()["auto_off"] == {"1": 60}
    # scène : éteindre la voie 1, allumer la voie 2
    s = client.post("/api/home/scenes", json={"name": "Nuit", "actions": [
        {"kind": "tuya", "id": "bf44444444444444444a", "dp": "1", "value": False},
        {"kind": "tuya", "id": "bf44444444444444444a", "dp": "2", "value": True}]}, headers=H).json()
    run = client.post(f"/api/home/scenes/{s['id']}/run", headers=H).json()
    assert run["ok"] and wait(lambda: f.dps["1"] is False and f.dps["2"] is True), f.dps
    assert client.post("/api/home/scenes", json={"name": "x", "actions": [{"kind": "rm -rf"}]}, headers=H).status_code == 400
    # tuiles par défaut puis personnalisées
    t = client.get("/api/me/tiles").json()
    assert not t["custom"] and {"id": f"s:{s['id']}", "size": "S"} in t["tiles"]
    assert client.put("/api/me/tiles", json={"tiles": [{"id": "t:bf44444444444444444a", "size": "L"}, {"id": "bad id!", "size": "S"}]}, headers=H).json()["tiles"] == [{"id": "t:bf44444444444444444a", "size": "L"}]
    # membre : pilote et lance les scènes, ne configure pas
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        assert m.post("/api/home/tuya/bf44444444444444444a", json={"dp": "2", "value": False}, headers=H).json()["ok"]
        assert wait(lambda: f.dps["2"] is False)
        assert m.post(f"/api/home/scenes/{s['id']}/run", headers=H).json()["ok"]
        assert m.put("/api/home/tuya/bf44444444444444444a/auto_off", json={"auto_off": {}}, headers=H).status_code == 403
        assert m.post("/api/home/scenes", json={"name": "y", "actions": []}, headers=H).status_code == 403
        assert m.get("/api/me/tiles").json()["tiles"] != []
    # coupure du cloud : profil Freebox « Tuya local »
    store.bind("bf44444444444444444a", "aa:bb:cc:dd:ee:44")
    box = FakeBox(); client.app.state.freebox = box
    st = client.put("/api/home/cloud", json={"blocked": True}, headers=H).json()
    assert box.profiles[0]["name"] == "Tuya local" and box.nc[1]["macs"] == ["aa:bb:cc:dd:ee:44"] and box.nc[1]["override"] is True
    assert st["covered"] == 1
    f.close()

def test_import_tuya_map_and_tiles(client, monkeypatch, tmp_path):
    from werkzeug.security import generate_password_hash
    hh = tmp_path / "hh"; hh.mkdir()
    (hh / "config.json").write_text(json.dumps({
        "users": {"alice": {"password_hash": generate_password_hash("x" * 12), "prefs": {"home": [
            {"id": "w:summary", "size": "m"}, {"id": "d:bf55555555555555555a", "size": "s"}, {"id": "w:cloud", "size": "s"}]}}},
        "devices": {"bf55555555555555555a": {"name": "Prise TV", "auto_off": {"1": 300}}},
        "links": []}))
    (hh / "inventory.json").write_text(json.dumps({"devices": [{"uid": "bf55555555555555555a", "mac": "10:D5:61:00:00:55", "ip": "192.168.1.55",
                                                                "tuya": {"id": "bf55555555555555555a", "version": "3.4"}}]}))
    (hh / "devices.json").write_text(json.dumps([{"id": "bf55555555555555555a", "name": "Prise TV", "key": KEY, "mapping": MAPPING}]))
    from app import importer
    from app.home import tuya_store as store
    monkeypatch.setattr(importer, "HOME_HUB", hh); monkeypatch.setattr(importer, "FREEBOX_AUDIT", tmp_path / "none")
    setup_admin(client, name="alice"); enable_totp(client)
    rep = client.post("/api/import/run", json={}, headers=H).json()
    d = store.get("bf55555555555555555a")
    assert d["mac"] == "10:d5:61:00:00:55" and d["version"] == "3.4" and d["auto_off"] == {"1": 300}
    assert rep["home_hub"]["tiles"] == ["alice"]
    assert client.get("/api/me/tiles").json()["tiles"] == [{"id": "w:devices", "size": "M"}, {"id": "t:bf55555555555555555a", "size": "S"}, {"id": "w:cloud", "size": "S"}]
