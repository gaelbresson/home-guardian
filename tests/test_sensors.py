"""Lot 9 : capteurs — reconnaissance, connexion ESPHome (faux objet), valeurs, événements, règles."""

import asyncio
import base64
import json
from types import SimpleNamespace as NS

from test_auth import H, setup_admin, enable_totp
from test_devices import host

MAC = "a0:b7:65:11:22:33"
KEY = base64.b64encode(b"k" * 32).decode()


# ------------------------------------------------------------------ faux objet ESPHome
class RequiresEncryptionAPIError(Exception): pass
class InvalidEncryptionKeyAPIError(Exception): pass
class BinarySensorInfo(NS): pass
class SensorInfo(NS): pass
class NumberInfo(NS): pass
class BinarySensorState(NS): pass
class SensorState(NS): pass


ENTITIES = [
    BinarySensorInfo(object_id="presence", key=1, name="Presence", device_class="occupancy", entity_category=0, disabled_by_default=False),
    SensorInfo(object_id="still_distance", key=2, name="Still Distance", unit_of_measurement="cm", device_class="distance",
               accuracy_decimals=0, entity_category=0, disabled_by_default=False),
    SensorInfo(object_id="g0_move_energy", key=3, name="G0 move energy", unit_of_measurement="%", device_class=None,
               accuracy_decimals=0, entity_category=2, disabled_by_default=False),
    NumberInfo(object_id="timeout", key=4, name="Timeout", unit_of_measurement="s", entity_category=1, disabled_by_default=False),
]


class FakeESP:
    instances = []

    def __init__(self, host, port, key, real_key=KEY):
        self.host, self.port, self.key, self.real_key = host, port, key, real_key
        self.on_state = None
        self.on_stop = None
        FakeESP.instances.append(self)

    async def connect(self, on_stop=None, login=False):
        if not self.key:
            raise RequiresEncryptionAPIError("encryption required")
        if self.key != self.real_key:
            raise InvalidEncryptionKeyAPIError("bad key")
        self.on_stop = on_stop

    async def device_info(self):
        return NS(name="detecteurp3", friendly_name="Détecteur Bureau", model="lolin_s2_mini", esphome_version="2026.11.2")

    async def list_entities_services(self):
        return ENTITIES, []

    def subscribe_states(self, cb):
        self.on_state = cb

    async def disconnect(self, force=False):
        pass


def setup(client, monkeypatch):
    setup_admin(client); enable_totp(client)
    from app.devices import registry
    from app.sensors import esphome
    FakeESP.instances = []
    monkeypatch.setattr(esphome, "client_factory", FakeESP)
    registry.sync_inventory([host(MAC, "detecteurp3", "192.168.1.42")])
    probe = {"ts": 1, "ip": "192.168.1.42", "open_ports": [6053], "mdns": [{"type": "_esphomelib._tcp.local"}]}
    registry.record_probe(MAC, probe)


def test_detection_and_discovery_event(client, monkeypatch):
    setup(client, monkeypatch)
    from app.sensors import connectors
    from app import events
    c = client.get("/api/sensors").json()["candidates"]
    assert [(x["mac"], x["kind"], x["ip"]) for x in c] == [(MAC, "esphome", "192.168.1.42")]
    assert [x["mac"] for x in connectors.announce_new()] == [MAC]
    assert connectors.announce_new() == []                            # annoncé une seule fois
    e = next(e for e in events.recent(10) if e["type"] == "sensor.discovered")
    from app.auto import i18n
    assert "detecteurp3" in i18n.event_text(e) and "ESPHome" in i18n.event_text(e)
    # l'identification reconnaît le port de l'API native
    from app.devices import registry
    assert registry.get(MAC)["identity"]["type"] == "iot"


def test_connect_errors_then_success(client, monkeypatch):
    setup(client, monkeypatch)
    r = client.post("/api/sensors/devices", json={"mac": MAC}, headers=H)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "sensor_key_required"
    r = client.post("/api/sensors/devices", json={"mac": MAC, "key": "pas-une-cle"}, headers=H)
    assert r.json()["detail"]["code"] == "sensor_key_format"
    r = client.post("/api/sensors/devices", json={"mac": MAC, "key": base64.b64encode(b"x" * 32).decode()}, headers=H)
    assert r.json()["detail"]["code"] == "sensor_key_invalid"
    r = client.post("/api/sensors/devices", json={"mac": MAC, "key": KEY}, headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["name"] == "Détecteur Bureau" and j["entities"] == 4 and j["visible"] == 2
    v = j["view"]
    assert v["candidates"] == [] and v["devices"][0]["name"] == "Détecteur Bureau"
    s = {x["id"].split("/")[1]: x for x in v["devices"][0]["sensors"]}
    assert s["presence"]["kind"] == "binary" and not s["presence"]["hidden"]
    assert s["g0_move_energy"]["hidden"] and s["timeout"]["hidden"]       # diagnostics et réglages masqués
    from app import security, db
    from app.sensors import connectors
    assert security.get_secret(connectors.secret_name(MAC)) == KEY
    assert KEY not in json.dumps(db.q("SELECT * FROM secrets"))             # stockée chiffrée
    from app import events
    assert any(a["action"] == "sensor.connect" and a["target"] == MAC for a in events.audit_log(10))


def test_session_values_events_and_rules(client, monkeypatch):
    setup(client, monkeypatch)
    from app import sensors, events, db
    from app.sensors import esphome, connectors
    from app.auto import engine
    monkeypatch.setattr(sensors, "OFF_DELAY", 0.05)
    assert client.post("/api/sensors/devices", json={"mac": MAC, "key": KEY}, headers=H).status_code == 200
    sid = f"{MAC}/presence"

    async def scenario():
        hub = connectors.SensorHub()
        task = asyncio.create_task(esphome.run(MAC, hub.address, lambda: KEY))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if FakeESP.instances and FakeESP.instances[-1].on_state:
                break
        esp = FakeESP.instances[-1]
        assert sensors.get_device(MAC)["status"] == "online"
        esp.on_state(BinarySensorState(key=1, state=True, missing_state=False))
        esp.on_state(SensorState(key=2, state=123.0, missing_state=False))
        esp.on_state(SensorState(key=3, state=float("nan"), missing_state=False))
        assert sensors.value(sid) is True and sensors.value(f"{MAC}/still_distance") == 123.0
        # passage bref à « off » puis retour : aucun événement « off »
        esp.on_state(BinarySensorState(key=1, state=False, missing_state=False))
        esp.on_state(BinarySensorState(key=1, state=True, missing_state=False))
        await asyncio.sleep(0.1)
        # vrai départ : annoncé après le délai
        esp.on_state(BinarySensorState(key=1, state=False, missing_state=False))
        assert sensors.value(sid) is False                                   # l'état, lui, est immédiat
        await asyncio.sleep(0.1)
        # l'objet se déconnecte
        await esp.on_stop(False)
        await asyncio.sleep(0.05)
        assert sensors.get_device(MAC)["status"] == "offline" and sensors.value(sid) is None
        task.cancel()

    asyncio.run(scenario())
    types = [e["type"] for e in reversed(events.recent(30)) if e["type"].startswith("sensor.")]
    assert types == ["sensor.on", "sensor.off", "sensor.offline"], types
    on = next(e for e in events.recent(30) if e["type"] == "sensor.on")
    from app.auto import i18n
    assert i18n.event_text(on) == "Détecteur Bureau — Presence : présence détectée"
    assert db.one("SELECT value FROM sensors WHERE id=?", (f"{MAC}/still_distance",))["value"] == "123.0"   # écrit au départ

    # règles : déclencheur sur ce capteur, conditions sur une mesure
    rule = {"name": "Bureau occupé", "trigger": {"type": "sensor.on", "sensor": sid},
            "conditions": [{"kind": "sensor_above", "sensor": f"{MAC}/still_distance", "value": 100}],
            "actions": [{"kind": "notify", "text": "Quelqu'un au bureau"}], "autonomy": "notify", "cooldown": 0}
    r = client.post("/api/auto/rules", json=rule, headers=H)
    assert r.status_code == 200, r.text
    bad = {**rule, "trigger": {"type": "sensor.on", "sensor": f"{MAC}/still_distance"}}       # pas binaire
    assert client.post("/api/auto/rules", json=bad, headers=H).status_code == 400
    rr = engine.get(r.json()["id"])
    ev_on = {"type": "sensor.on", "device": MAC, "data": {"sensor": sid}}
    assert engine.trigger_matches(rr, ev_on) and not engine.trigger_matches(rr, {**ev_on, "data": {"sensor": "x"}})
    assert not engine.conditions_ok(rr, ev_on)                       # objet hors ligne : mesure inconnue
    sensors.set_status(MAC, "online")
    assert engine.conditions_ok(rr, ev_on)                           # 123 cm > 100
    sensors.update(f"{MAC}/still_distance", 50, ts=10 ** 10)
    assert not engine.conditions_ok(rr, ev_on)


def test_member_view_pause_and_remove(client, monkeypatch):
    setup(client, monkeypatch)
    assert client.post("/api/sensors/devices", json={"mac": MAC, "key": KEY}, headers=H).status_code == 200
    from app import sensors, security
    from app.sensors import connectors
    sid_hidden = f"{MAC}/g0_move_energy"
    r = client.patch(f"/api/sensors/{MAC}/g0_move_energy", json={"hidden": False, "label": "Énergie G0"}, headers=H)
    assert r.status_code == 200 and r.json()["display_name"] == "Énergie G0" and not r.json()["hidden"]
    r = client.put(f"/api/sensors/devices/{MAC}", json={"enabled": False}, headers=H).json()
    assert r["devices"][0]["enabled"] is False
    r = client.delete(f"/api/sensors/devices/{MAC}", headers=H).json()
    assert r["devices"] == [] and [c["mac"] for c in r["candidates"]] == [MAC]
    assert sensors.get(sid_hidden) is None and security.get_secret(connectors.secret_name(MAC)) is None
