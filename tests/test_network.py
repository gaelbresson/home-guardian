import asyncio, json, time
import pytest
from test_auth import H, setup_admin, enable_totp
from test_devices import host

NOW = time.time()


class NetBox:
    """Freebox simulée pour le bilan : réponses par chemin, écritures enregistrées."""
    base = "http://192.168.1.254"

    def __init__(self, **over):
        self.state, self.permissions = "connected", {"settings": True, "parental": True, "profile": True}
        self.calls = []
        self.R = {
            "/system/": {"firmware_version": "4.9.0", "board_name": "fbxgw7r", "uptime_val": 200000,
                         "sensors": [{"id": "temp_cpum", "name": "CPU", "value": 80}, {"id": "temp_hdd", "name": "Disque", "value": 40}],
                         "fans": [{"name": "Ventilateur", "value": 1800}], "disk_status": "active"},
            "/connection/": {"state": "up", "media": "ftth", "type": "ethernet", "bandwidth_down": 8_000_000_000,
                             "bandwidth_up": 700_000_000, "ipv4": "82.1.2.3", "ipv6": "2a01::1"},
            "/connection/ftth/": {"sfp_has_power_report": True, "sfp_pwr_rx": -1900, "sfp_pwr_tx": 300, "sfp_model": "F-MDCONU3A"},
            "/connection/logs/": [{"type": "link", "state": "up", "date": NOW - 86400 * 20}],
            "/connection/ipv6/config/": {"ipv6_enabled": True, "ipv6_firewall": False},
            "/connection/config/": {"remote_access": True, "is_secure_pass": True, "remote_access_port": 30000,
                                    "allow_token_request": True, "ping": False},
            "/dhcp/config/": {"dns": ["192.168.1.254", ""]},
            "/wifi/state/": {"expected_phys": [{"band": "2d4g", "detected": True}]},
            "/wifi/config/": {"enabled": True, "power_saving": False},
            "/wifi/planning/": {"use_planning": False},
            "/wifi/ap/": [{"id": 0, "name": "2.4G", "config": {"band": "2d4g"}, "status": {"state": "active", "primary_channel": 6, "channel_width": 20}}],
            "/wifi/ap/0/channel_usage/": [{"channel": 1, "rx_busy_percent": 12}, {"channel": 6, "rx_busy_percent": 70}, {"channel": 11, "rx_busy_percent": 40}],
            "/wifi/ap/0/neighbors/": [{"channel": 6}, {"channel": 11}],
            "/wifi/bss/": [{"id": "F4:CA:E5:00:00:01", "phy_id": 0, "config": {"enabled": True, "ssid": "Maison", "encryption": "wpa2_psk_ccmp",
                                                                   "wps_enabled": True, "key": "Zq9xW"}, "status": {"sta_count": 2}}],
            "/repeater/": [],
            "/lan/browser/pub/": [
                {"l2ident": {"id": "aa:bb:cc:00:00:31"}, "primary_name": "Prise-ESP", "active": True,
                 "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.31", "active": True}],
                 "access_point": {"type": "gateway", "mac": "f4:ca:e5:00:00:01",
                                  "wifi_information": {"band": "2d4g", "signal": -82, "standard": "g", "phy_rx_rate": 110, "phy_tx_rate": 90, "sess_duration": 5000}}},
                {"l2ident": {"id": "aa:bb:cc:00:00:32"}, "primary_name": "iPhone", "active": True,
                 "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.32", "active": True}],
                 "access_point": {"type": "gateway", "wifi_information": {"band": "5g", "signal": -55, "standard": "ax", "phy_rx_rate": 8000, "phy_tx_rate": 7000}}}],
            "/fw/redir/": [{"enabled": True, "ip_proto": "tcp", "wan_port_start": 3389, "wan_port_end": 3389, "lan_ip": "192.168.1.20", "lan_port": 3389}],
            "/fw/dmz/": {"enabled": False},
            "/upnpigd/config/": {"enabled": True},
            "/upnpigd/redir/": [],
            "/ftp/config/": {"enabled": False},
            "/vpn/": [], "/vpn/user/": [], "/vpn/connection/": [],
            "/dhcp/static_lease/": [],
            "/player/": [],
        }
        self.R.update(over)

    async def get(self, path):
        return await self.request("GET", path)

    async def stop(self):
        pass

    def status(self):
        return {"state": self.state}

    async def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            if path.startswith("/lan/browser/pub/ether-"):
                mac = path.rsplit("ether-", 1)[1]
                return next((h for h in self.R["/lan/browser/pub/"] if h["l2ident"]["id"] == mac), {})
            return json.loads(json.dumps(self.R.get(path, {})))
        if method == "PUT" and path == "/connection/ipv6/config/":
            self.R[path].update(body)
        if method == "POST" and path == "/rrd/":
            return {"data": [{"time": int(NOW) - 600 * i, "rate_up": 1000, "rate_down": 50000,
                              "rx_1": 10, "tx_1": 20} for i in range(10)]}
        return {}


class FakeNet:
    def __init__(self, loss=0.0, avg=4.0):
        self.loss, self.avg = loss, avg

    def ping(self, ip, count=10, ports=None):
        lost = int(count * self.loss)
        series = [None] * lost + [self.avg] * (count - lost)
        from app.network.measure import stats
        return {"method": "icmp", **stats(series)}

    dns = staticmethod(lambda n: 12.0)
    https = staticmethod(lambda u: (40, 204))
    download = staticmethod(lambda: 850.0)
    latest_posts = staticmethod(lambda: [{"product": "Freebox Server (Delta)", "version": "4.9.6", "date": NOW - 30 * 86400, "link": ""}])


def run(c, ck):
    return asyncio.get_event_loop().run_until_complete(ck.run("manual", "alice")) if False else None


@pytest.fixture
def box(client):
    setup_admin(client); enable_totp(client)
    from app.network.checkup import Checkup
    from app.network.wifitest import WifiTester
    b = NetBox()
    client.app.state.freebox = b
    client.app.state.checkup = Checkup(b, None, FakeNet())
    client.app.state.wifitest = WifiTester(b, FakeNet(loss=0.1, avg=45))
    return b


def wait_state(client, path, key, t=10):
    end = time.time() + t
    while time.time() < end:
        r = client.get(path).json()
        if key(r):
            return r
        time.sleep(0.1)
    raise AssertionError(r)


def test_checkup_findings_score_and_fix(client, box):
    from app.devices import registry
    registry.sync_inventory([host("aa:bb:cc:00:00:31", "Prise-ESP", "192.168.1.31"), host("aa:bb:cc:00:00:32", "iPhone", "192.168.1.32")])
    assert client.post("/api/network/checkup", headers=H).json()["started"]
    r = wait_state(client, "/api/network/checkup", lambda r: r["checkup"] and not r["state"]["running"])
    c = r["checkup"]
    codes = {f["code"]: f for f in c["findings"]}
    for code in ("inet_up", "fibre_ok", "speed_ok", "fw_old", "radio_busy", "weak_clients", "legacy_clients",
                 "wps_on", "wifi_key_short", "ipv6_fw_off", "remote_access", "token_request", "redir_sensitive",
                 "upnp_on", "dev_unknown"):
        assert code in codes, (code, sorted(codes))
    assert codes["radio_busy"]["fix"]["id"] == "wifi_channel:0:1"            # canal 1 : 12 % au lieu de 70 %
    assert codes["fw_old"]["fix"]["id"] == "reboot:server" and codes["fw_old"]["fix"]["reboot"]
    assert "Prise-ESP -82 dBm" in codes["weak_clients"]["detail"]
    assert "Zq9xW" not in json.dumps(c)                                     # la clé Wi-Fi ne sort jamais
    assert 0 <= c["score"] < 100 and c["kpis"]["download_mbps"] == 850.0
    assert any(s["id"] == "security" for s in c["sections"])
    # anglais
    client.put("/api/me/prefs", json={"lang": "en"}, headers=H)
    en = client.get("/api/network/checkup").json()["checkup"]
    assert any(f["title"] == "IPv6 firewall is off" for f in en["findings"])
    # correction proposée → appliquée ; non proposée → refusée
    assert client.post("/api/network/fix", json={"id": "ipv6_firewall_on"}, headers=H).json()["ok"]
    assert box.R["/connection/ipv6/config/"]["ipv6_firewall"] is True
    wps = codes["wps_on"]["fix"]["id"]
    assert wps == "wps_off:F4:CA:E5:00:00:01"
    assert client.post("/api/network/fix", json={"id": wps}, headers=H).json()["ok"]
    assert ("PUT", "/wifi/bss/F4:CA:E5:00:00:01", {"config": {"wps_enabled": False}}) in box.calls
    assert client.post("/api/network/fix", json={"id": "upnp_on"}, headers=H).status_code == 400
    assert client.post("/api/network/fix", json={"id": "reboot:repeater:1"}, headers=H).status_code == 400
    from app import events
    assert any(e["type"] == "network.checkup" for e in events.recent(20))


def test_checkup_diff_detects_new_forward_and_vpn_user(client, box):
    client.post("/api/network/checkup", headers=H)
    wait_state(client, "/api/network/checkup", lambda r: r["checkup"] and not r["state"]["running"])
    box.R["/fw/redir/"].append({"enabled": True, "ip_proto": "udp", "wan_port_start": 51820, "wan_port_end": 51820,
                                "lan_ip": "192.168.1.40", "lan_port": 51820})
    box.R["/vpn/user/"] = [{"login": "intrus"}]
    box.R["/connection/config/"]["remote_access_port"] = 31000
    first = client.get("/api/network/checkup").json()["checkup"]["id"]
    client.post("/api/network/checkup", headers=H)
    c = wait_state(client, "/api/network/checkup", lambda r: r["checkup"]["id"] != first and not r["state"]["running"])["checkup"]
    codes = [f["code"] for f in c["findings"]]
    assert "new_redir" in codes and "new_vpn_user" in codes and "setting_changed" in codes
    from app import events
    e = next(e for e in events.recent(10) if e["type"] == "network.checkup")
    assert e["severity"] == "warning" and any("intrus" in x["fr"] for x in e["data"]["new_critical"])


def test_member_view_is_limited(client, box):
    client.post("/api/network/checkup", headers=H)
    wait_state(client, "/api/network/checkup", lambda r: r["checkup"] and not r["state"]["running"])
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        c = m.get("/api/network/checkup").json()["checkup"]
        assert {f["section"] for f in c["findings"]} <= {"internet", "freebox", "wifi", "repeaters", "players"}
        assert all("fix" not in f for f in c["findings"])
        assert m.post("/api/network/checkup", headers=H).status_code == 403
        assert m.post("/api/network/fix", json={"id": "ipv6_firewall_on"}, headers=H).status_code == 403


def test_wifi_test(client, box):
    assert client.post("/api/network/wifi-test/aa:bb:cc:00:00:31", headers=H).json()["started"]
    r = wait_state(client, "/api/network/wifi-test/aa:bb:cc:00:00:31", lambda r: r["job"]["state"] != "running", t=20)
    assert r["job"]["state"] == "done", r
    codes = [f["code"] for f in r["last"]["findings"]]
    assert "wt_signal_crit" in codes and "wt_loss_crit" in codes and "wt_legacy" in codes and "wt_channel_crit" in codes
    assert r["last"]["score"] < 50
    w = client.get("/api/network/wifi").json()["devices"]
    assert w[0]["mac"] == "aa:bb:cc:00:00:31" and w[0]["last_test"]["score"] == r["last"]["score"]
    # appareil hors ligne
    client.post("/api/network/wifi-test/aa:bb:cc:00:00:99", headers=H)
    r = wait_state(client, "/api/network/wifi-test/aa:bb:cc:00:00:99", lambda r: r["job"]["state"] != "running")
    assert r["job"]["error"] == "device_offline"


def test_traffic_counters_and_night_rule(client, box):
    from app.network import traffic
    from app.devices import registry
    registry.sync_inventory([host("aa:bb:cc:00:00:31", "Prise-ESP", "192.168.1.31")])
    night = time.mktime(time.localtime()[:3] + (2, 0, 0, 0, 0, -1)) - 86400 * (0 if time.localtime().tm_hour >= 6 else 1)
    st = lambda up, down: [{"mac": "AA:BB:CC:00:00:31", "rx_bytes": up, "tx_bytes": down}]
    assert traffic.record(st(1000, 5000), now=night) == 0                 # premier relevé : référence
    assert traffic.record(st(1000 + 400 * 1048576, 9000), now=night + 300) == 1
    assert traffic.record(st(100, 50), now=night + 600) == 1              # remise à zéro du compteur
    d = client.get("/api/network/traffic/device/aa:bb:cc:00:00:31?hours=48").json()
    assert d["totals"]["up"] == 400 * 1048576 + 100 and d["points"]
    assert traffic.night_uploads(hours=48)["aa:bb:cc:00:00:31"] >= 400 * 1048576
    wan = client.get("/api/network/traffic/wan").json()
    assert wan["points"] and wan["points"][0][2] == 400000
    ports = client.get("/api/network/traffic/ports").json()
    assert ports["ports"][0]["port"] == 1


def test_fix_ids_are_whitelisted():
    from app.network import fixes
    assert fixes.calls("wifi_channel:0:6") == [("PUT", "/wifi/ap/0", {"config": {"primary_channel": 6}})]
    assert fixes.calls("wps_off:F4:CA:E5:12:34:56") == [("PUT", "/wifi/bss/F4:CA:E5:12:34:56", {"config": {"wps_enabled": False}})]
    assert fixes.calls("wps_off:bss0")[0][1] == "/wifi/bss/bss0"
    for bad in ("wps_off:F4:CA:E5:12:34", "wps_off:../system", "wifi_channel:0:13", "reboot:server:x", "rm -rf", "wifi_channel:0:6:1", "../system/reboot"):
        with pytest.raises(ValueError):
            fixes.calls(bad)
