import json, os, tempfile
import httpx, pytest
from test_auth import H, setup_admin, enable_totp

def host(mac, name, ip, online=True, **kw):
    return {"l2ident": {"id": mac}, "primary_name": name, "reachable": online, "active": online,
            "l3connectivities": [{"addr": ip, "af": "ipv4", "active": True}], **kw}

def test_registry_bootstrap_events_and_identity(client):
    from app import events
    from app.devices import registry
    n = registry.sync_inventory([host("aa:00:00:00:00:01", "PC-Alice", "192.168.1.20", host_type="workstation"),
                                 host("5a:11:22:33:44:55", "iPhone-de-Bob", "192.168.1.114", host_type="smartphone")])
    assert n == 2
    ev = [e["type"] for e in events.recent(20)]
    assert "devices.inventory" in ev and "device.new" not in ev        # premier inventaire : silencieux
    # nouvel appareil ensuite -> device.new (avertissement)
    registry.upsert_host(host("de:ad:be:ef:00:02", "ESP_3A1F2C", "192.168.1.66", vendor_name="Espressif"), True, "realtime")
    e = events.recent(1)[0]
    assert e["type"] == "device.new" and e["severity"] == "warning" and e["device"] == "de:ad:be:ef:00:02"
    # identité passive
    d = registry.get("5a:11:22:33:44:55")
    assert d["identity"]["type"] == "smartphone" and d["identity"]["os"] == "iOS"
    assert registry.summary(d)["random_mac"] is True
    esp = registry.get("de:ad:be:ef:00:02")
    assert esp["identity"]["type"] == "iot"
    # départ puis retour d'un appareil bloqué -> critique
    registry.set_trust("de:ad:be:ef:00:02", "blocked")
    registry.upsert_host(host("de:ad:be:ef:00:02", "ESP_3A1F2C", "192.168.1.66", online=False), False)
    registry.upsert_host(host("de:ad:be:ef:00:02", "ESP_3A1F2C", "192.168.1.66"), True)
    e = events.recent(1)[0]
    assert e["type"] == "device.reachable" and e["severity"] == "critical"

def test_probe_and_identity_change(client):
    from app import events
    from app.devices import registry
    registry.sync_inventory([host("aa:00:00:00:00:01", "nas", "192.168.1.20")])
    p1 = {"ip": "192.168.1.20", "ts": 1000, "open_ports": [22, 80], "services": [
        {"port": 22, "service": "SSH", "banner": "SSH-2.0-OpenSSH_8.9p1 Ubuntu-3ubuntu0.6"},
        {"port": 80, "service": "HTTP", "title": "Synology DiskStation"}], "extra": {}, "netbios": None, "mdns": None}
    registry.record_probe("aa:00:00:00:00:01", p1)
    d = registry.get("aa:00:00:00:00:01")
    assert d["identity"]["type"] == "nas" and "Ubuntu" in d["identity"]["os"]
    assert not any(e["type"] == "device.identity_changed" for e in events.recent(10))   # premier sondage : pas d'alerte
    p2 = {**p1, "ts": 2000, "open_ports": [22, 23, 80], "services": p1["services"] + [{"port": 23, "service": "Telnet", "banner": "login:"}]}
    registry.record_probe("aa:00:00:00:00:01", p2)
    e = events.recent(1)[0]
    assert e["type"] == "device.identity_changed" and e["data"]["changes"]["opened_ports"] == [23]
    prof = registry.profile("aa:00:00:00:00:01")
    assert any("Telnet" in r["text"] for r in prof["risks"])

def test_api_permissions_and_localization(client):
    from app.devices import registry
    setup_admin(client); secret, codes = enable_totp(client)
    registry.sync_inventory([host("5a:11:22:33:44:55", "iPhone-de-Bob", "192.168.1.114", host_type="smartphone")])
    r = client.get("/api/devices").json()
    assert r["devices"][0]["kind"].startswith("Smartphone")
    d = client.get("/api/devices/5a:11:22:33:44:55").json()["device"]
    assert d["type_label"] == "Smartphone" and d["risks"][0]["sev"] == "info" and "privée" in d["risks"][0]["text"]
    client.put("/api/me/prefs", json={"lang": "en"}, headers=H)
    d = client.get("/api/devices/5a:11:22:33:44:55").json()["device"]
    assert "Private" in d["risks"][0]["text"] and d["type_confidence"] in ("high", "medium", "low")
    assert client.patch("/api/devices/5a:11:22:33:44:55", json={"name": "iPhone Bob", "room": "Chambre"}, headers=H).json()["name"] == "iPhone Bob"
    assert client.post("/api/devices/5a:11:22:33:44:55/trust", json={"trust": "known"}, headers=H).status_code == 200
    assert client.get("/api/devices/zz").status_code == 400
    # membre : lecture seule, sans risques ni services
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        assert m.get("/api/devices").status_code == 200
        det = m.get("/api/devices/5a:11:22:33:44:55").json()["device"]
        assert "risks" not in det and "services" not in det
        assert m.patch("/api/devices/5a:11:22:33:44:55", json={"name": "x"}, headers=H).status_code == 403
        assert m.post("/api/devices/5a:11:22:33:44:55/block", headers=H).status_code == 403

class FakeBox:
    """Freebox minimale pour le blocage : filtrage MAC Wi-Fi et profils / contrôle d'accès."""
    def __init__(self):
        self.state, self.permissions = "connected", {"settings": True}
        self.wifi = {"mac_filter_state": "disabled"}; self.filters = []; self.profiles = []; self.nc = {}
    async def get(self, path):
        return await self.request("GET", path)
    async def stop(self):
        pass
    def status(self):
        return {"state": self.state}
    async def request(self, method, path, body=None):
        if path == "/wifi/config/":
            if method == "PUT": self.wifi.update(body)
            return self.wifi
        if path == "/wifi/mac_filter/":
            if method == "POST":
                self.filters.append({"id": body["mac"] + "-blacklist", **body}); return self.filters[-1]
            return self.filters
        if path.startswith("/wifi/mac_filter/") and method == "DELETE":
            fid = path.rsplit("/", 1)[1]; self.filters = [f for f in self.filters if f["id"] != fid]; return {}
        if path == "/profile/":
            if method == "POST":
                p = {"id": len(self.profiles) + 1, **body}; self.profiles.append(p); return p
            return self.profiles
        if path.startswith("/network_control/"):
            pid = int(path.rsplit("/", 1)[1])
            if method == "PUT": self.nc[pid] = body
            return self.nc.get(pid, {"macs": []})
        return {}

def test_block_unblock_isolate(client):
    from app.devices import registry
    setup_admin(client); enable_totp(client)
    registry.sync_inventory([host("de:ad:be:ef:00:02", "ESP", "192.168.1.66")])
    box = FakeBox(); client.app.state.freebox = box
    r = client.post("/api/devices/de:ad:be:ef:00:02/block", headers=H).json()
    assert r["ok"] and r["report"] == {"wifi": "ok", "internet": "ok"}
    assert box.wifi["mac_filter_state"] == "blacklist" and box.filters[0]["type"] == "blacklist"
    assert box.profiles[0]["name"] == "home-guardian isolement" and box.nc[1]["macs"] == ["de:ad:be:ef:00:02"]
    assert box.nc[1]["override"] is True and box.nc[1]["override_mode"] == "denied"
    d = registry.get("de:ad:be:ef:00:02")
    assert d["trust"] == "blocked" and d["wifi_blocked"] and d["isolated"]
    # « connu » impossible tant que bloqué
    assert client.post("/api/devices/de:ad:be:ef:00:02/trust", json={"trust": "known"}, headers=H).json()["detail"]["code"] == "unblock_first"
    r = client.post("/api/devices/de:ad:be:ef:00:02/unblock", headers=H).json()
    assert r["report"] == {"wifi": "ok", "internet": "ok"} and box.filters == [] and box.nc[1]["macs"] == []
    d = registry.get("de:ad:be:ef:00:02")
    assert d["trust"] == "unknown" and not d["wifi_blocked"] and not d["isolated"]
    # sans le droit « modification des réglages » : refus explicite
    box.permissions = {}
    assert client.post("/api/devices/de:ad:be:ef:00:02/isolate", headers=H).json()["detail"]["code"] == "freebox_no_settings_permission"
    # liste blanche active : blocage Wi-Fi refusé sans rien modifier, isolement quand même tenté
    box.permissions = {"settings": True}; box.wifi["mac_filter_state"] = "whitelist"
    r = client.post("/api/devices/de:ad:be:ef:00:02/block", headers=H).json()
    assert r["report"]["wifi"] != "ok" and r["report"]["internet"] == "ok"

def test_import(client, monkeypatch, tmp_path):
    from werkzeug.security import generate_password_hash
    hh = tmp_path / "hh"; fa = tmp_path / "fa"; hh.mkdir(); fa.mkdir()
    (hh / "config.json").write_text(json.dumps({
        "users": {"Alice": {"password_hash": generate_password_hash("mot-de-passe-hh"), "version": 1, "created": 1700000000,
                           "prefs": {"theme": "dark", "accent": "teal"}}},
        "devices": {"bfa9ca2e3eba31fe97navo": {"name": "Prise salon", "room": "Salon", "icon": "plug", "auto_off": 300}},
        "links": [{"id": "l1", "a": {"uid": "bfa9ca2e3eba31fe97navo", "dp": "1"}, "b": {"uid": "x", "dp": "1"}}],
        "ha_url": "http://ha.local:8123", "ha_token": "jeton-ha", "secret_key": "s"}))
    (hh / "inventory.json").write_text(json.dumps({"devices": [{"uid": "bfa9ca2e3eba31fe97navo", "mac": "10:D5:61:00:00:01", "ip": "192.168.1.50",
                                                                "hostname": "wlan0", "vendor": "Tuya", "first_seen": 1700000000}]}))
    (hh / "devices.json").write_text(json.dumps([{"name": "Prise salon", "id": "bfa9ca2e3eba31fe97navo", "key": "clef-locale"}]))
    (fa / "devices.json").write_text(json.dumps({"aa:bb:cc:00:00:09": {"status": "known", "label": "TV-Salon"},
                                                 "de:ad:be:ef:00:02": {"status": "blocked", "label": "Intrus", "freebox_blocked": True}}))
    (fa / "probes.json").write_text(json.dumps({"aa:bb:cc:00:00:09": {"ip": "192.168.1.30", "ts": 1700000500, "open_ports": [8009],
                                                                     "services": [], "extra": {}, "netbios": None, "mdns": None}}))
    from app import importer, security, db
    from app.devices import registry
    monkeypatch.setattr(importer, "HOME_HUB", hh); monkeypatch.setattr(importer, "FREEBOX_AUDIT", fa)
    setup_admin(client, name="admin"); enable_totp(client)
    pv = client.get("/api/import/preview").json()
    assert pv["home_hub"]["accounts"] == ["Alice"] and pv["home_hub"]["tuya_keys"] == 1 and pv["freebox_audit"]["blocked"] == 1
    rep = client.post("/api/import/run", json={}, headers=H).json()
    assert rep["home_hub"]["accounts"] == ["Alice"] and rep["home_hub"]["tuya_keys"] == 1
    plug = registry.get("10:d5:61:00:00:01")
    assert plug["name"] == "Prise salon" and plug["room"] == "Salon" and plug["icon"] == "plug"
    assert json.loads(security.get_secret("tuya_devices"))[0]["key"] == "clef-locale"
    assert "clef-locale" not in json.dumps(db.q("SELECT value FROM secrets"))
    assert security.get_secret("ha_token") == "jeton-ha"
    assert db.get_setting("import.home_hub.tuya")["devices"]["bfa9ca2e3eba31fe97navo"]["auto_off"] == 300
    assert registry.get("de:ad:be:ef:00:02")["trust"] == "blocked" and registry.get("de:ad:be:ef:00:02")["wifi_blocked"]
    tv = registry.get("aa:bb:cc:00:00:09")
    assert tv["trust"] == "known" and tv["name"] == "TV-Salon" and tv["identity"]["type"] == "cast"
    # le compte importé se connecte avec son mot de passe home-hub, puis doit activer la double authentification
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as g:
        r = g.post("/api/auth/login", json={"username": "Alice", "password": "mot-de-passe-hh"}, headers=H)
        assert r.json()["mfa_setup_required"] is True
    # relancer l'import ne crée pas de doublon et n'écrase rien
    registry.update("10:d5:61:00:00:01", {"name": "Prise renommée"})
    rep2 = client.post("/api/import/run", json={}, headers=H).json()
    assert rep2["home_hub"]["accounts"] == [] and registry.get("10:d5:61:00:00:01")["name"] == "Prise renommée"
