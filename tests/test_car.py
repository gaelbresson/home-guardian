"""Voiture (compte My Dacia) : configuration, relevé, erreurs, droits."""

from types import SimpleNamespace as NS

from datetime import timedelta, timezone

from renault_api.exceptions import RenaultException
from renault_api.kamereon.exceptions import KamereonResponseException

from test_auth import H, setup_admin, enable_totp


class FakeSpring:
    sent = []

    async def set_ac_start(self, temperature):
        FakeSpring.sent.append(("hvac_on", temperature))

    async def set_ac_stop(self):
        FakeSpring.sent.append(("hvac_off",))

    async def set_charge_start(self):
        raise RenaultException("err.func.wired.low.battery.level")

    async def set_charge_stop(self):
        FakeSpring.sent.append(("charge_stop",))

    async def get_battery_status(self):
        return NS(batteryLevel=64, batteryAutonomy=140, timestamp="2026-12-18T08:00:00Z", plugStatus=1,
                  chargingStatus=1.0, chargingRemainingTime=95, chargingInstantaneousPower=6.6)

    async def get_cockpit(self):
        return NS(totalMileage=12345.6)

    async def get_hvac_status(self):
        raise RenaultException("err.func.wired.forbidden")   # relevé refusé : simplement absent

    asked = []

    def charges(self):
        from app.home.car import month_starts
        cur, prev, old = month_starts(4)[0], month_starts(4)[1], month_starts(4)[3]
        iso = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return [(cur + timedelta(days=1, hours=10), 7.85, 250), (cur + timedelta(hours=1), 8.95, 282), (cur + timedelta(days=2), 0.0, 0),   # 1 h du matin, heure locale
                (prev + timedelta(days=16), 9.1, 560), (old + timedelta(days=3), 5.0, 100)], iso

    async def get_charges(self, start, end):
        FakeSpring.asked.append(start)
        rows, iso = self.charges()
        found = [{"chargeStartDate": iso(d), "chargeEnergyRecovered": k, "chargeDuration": m}
                 for d, k, m in rows if start <= d.astimezone() < end]
        if not found:
            raise KamereonResponseException("err.func.wired.notFound", "No charge history found")
        return NS(raw_data={"charges": found + [{"chargeStartDate": None}]})   # ligne incomplète ignorée

    async def get_location(self):
        return NS(gpsLatitude=48.85, gpsLongitude=2.35, lastUpdateTime="2026-12-18T07:55:00Z")


def test_car(client, monkeypatch):
    from app.home import car
    calls = []

    async def fake_connect(http, email, password):
        calls.append(email)
        if password != "bon":
            raise car.CarError("car_login")
        return [("AB-123-CD", "DACIA SPRING", FakeSpring())]

    monkeypatch.setattr(car, "_connect", fake_connect)
    setup_admin(client); enable_totp(client)
    assert client.get("/api/home/car", headers=H).json()["configured"] is False

    r = client.put("/api/home/car/config", json={"email": "moi@exemple.fr", "password": "faux"}, headers=H)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "car_login"
    assert client.get("/api/home/car", headers=H).json()["error"] == "car_login"

    r = client.put("/api/home/car/config", json={"email": "moi@exemple.fr", "password": "bon"}, headers=H)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["error"] is None and v["email"] == "moi@exemple.fr" and "password" not in r.text
    c = v["vehicles"][0]
    assert (c["name"], c["battery"], c["autonomy"], c["plugged"], c["charging"], c["mileage"], c["lat"]) == \
        ("AB-123-CD", 64, 140, True, True, 12345.6, 48.85)
    assert "ext_temp" not in c
    ms = [s.strftime("%Y-%m") for s in car.month_starts(4)]
    assert c["months"] == [{"month": ms[0], "count": 2, "kwh": 16.8, "minutes": 532},
                           {"month": ms[1], "count": 1, "kwh": 9.1, "minutes": 560},
                           {"month": ms[3], "count": 1, "kwh": 5.0, "minutes": 100}]
    assert len(FakeSpring.asked) == car.HISTORY_MONTHS and len(c["months_done"]) == car.HISTORY_MONTHS
    assert v["price"] > 0

    # relevé suivant : seuls le mois en cours et le précédent sont redemandés, l'historique est gardé
    FakeSpring.asked.clear()
    svc = client.app.state.car
    svc._last = 0
    client.post("/api/home/car/refresh", headers=H)
    assert len(FakeSpring.asked) == 2
    assert len(client.get("/api/home/car", headers=H).json()["vehicles"][0]["months"]) == 3

    # actualisation manuelle trop rapprochée : relevé précédent, sans nouvel appel
    n = len(calls)
    assert client.post("/api/home/car/refresh", headers=H).json()["vehicles"][0]["battery"] == 64
    assert len(calls) == n

    # commandes : envoyées, refusées par la voiture, mauvaises valeurs
    cmd = lambda i, body: client.post(f"/api/home/car/{i}/command", json=body, headers=H)
    assert cmd(0, {"action": "hvac_on", "temperature": 22}).status_code == 200
    assert cmd(0, {"action": "hvac_off"}).status_code == 200
    assert cmd(0, {"action": "charge_stop"}).status_code == 200
    assert FakeSpring.sent == [("hvac_on", 22.0), ("hvac_off",), ("charge_stop",)]
    r = cmd(0, {"action": "charge_start"})
    assert r.status_code == 502 and r.json()["detail"]["code"] == "car_command_refused" and "low.battery" in r.json()["detail"]["message"]
    assert cmd(3, {"action": "hvac_off"}).status_code == 404
    assert cmd(0, {"action": "hvac_on", "temperature": 40}).status_code == 422
    assert cmd(0, {"action": "horn"}).status_code == 422

    # mot de passe conservé si non renvoyé ; délier efface tout
    client.put("/api/home/car/config", json={"email": "moi@exemple.fr"}, headers=H)
    assert client.get("/api/home/car", headers=H).json()["configured"] is True
    client.put("/api/home/car/config", json={"email": ""}, headers=H)
    v = client.get("/api/home/car", headers=H).json()
    assert v["configured"] is False and v["vehicles"] == []

    # tuile acceptée sur le tableau de bord
    r = client.put("/api/me/tiles", json={"tiles": [{"id": "w:car", "size": "M"}]}, headers=H)
    assert r.json()["tiles"] == [{"id": "w:car", "size": "M"}]


def test_car_ledger(client, monkeypatch):
    from app import db
    from app.home import car
    setup_admin(client); enable_totp(client)
    monkeypatch.setattr(car, "AUTO_FROM", "2026-12")
    # relevé fourni : saisi à la main, une décimale à virgule passe par l'interface, ici en nombre
    for m, n, k in (("2025-12", 7, 89.9), ("2026-11", 8, 125.25)):
        assert client.put(f"/api/home/car/ledger/{m}", json={"count": n, "kwh": k}, headers=H).status_code == 200
    assert client.put("/api/home/car/ledger/2026-13", json={"count": 1, "kwh": 1}, headers=H).status_code == 400
    assert client.put("/api/home/car/ledger", json={"uplift": 10}, headers=H).json()["uplift"] == 10

    # mois Renault : avant AUTO_FROM ignorés, ensuite recopiés et majorés ; un mois sans donnée est signalé
    v = [{"months": [{"month": "2026-12", "count": 2, "kwh": 20.0, "minutes": 1}, {"month": "2026-11", "count": 1, "kwh": 1.0, "minutes": 1}],
          "months_done": ["2026-11", "2026-12", "2027-01"]}]
    car.record_auto(v)
    v[0]["months"][0] = {"month": "2026-12", "count": 3, "kwh": 31.5, "minutes": 2}
    car.record_auto(v)   # une recharge de plus : annoncée
    ev = db.q("SELECT * FROM events WHERE type='car.charge'")
    assert len(ev) == 1 and '"kwh": 11.5' in ev[0]["data"]

    years = {y["end_year"]: y for y in client.get("/api/home/car/ledger", headers=H).json()["years"]}
    y26, y27 = years[2026], years[2027]
    assert {k: y26["months"][0][k] for k in ("month", "count", "kwh", "source")} == {"month": "2025-12", "count": 7, "kwh": 89.9, "source": "manual"}
    assert y26["months"][-1]["kwh"] == 125.25 and y26["total_count"] == 15 and not y26["complete"]
    dec = y27["months"][0]
    assert (dec["month"], dec["count"], dec["kwh"], dec["battery_kwh"], dec["source"]) == ("2026-12", 3, 34.65, 31.5, "renault")
    assert y27["months"][1]["empty"] is True and y27["months"][2]["source"] is None

    r = client.get("/api/home/car/ledger/2026.csv", headers=H)
    assert r.status_code == 200 and r.text == ("mois,Nombre de charges,Energie(Kwh),Prix kWh (EUR TTC),Cout (EUR TTC)\n"
                                             "12/2025,7,89.90,0.1952,17.55\n11/2026,8,125.25,0.2001,25.06\n")
    assert client.get("/api/home/car/ledger/1999.csv", headers=H).status_code == 404
    # effacer une saisie
    client.put("/api/home/car/ledger/2025-12", json={}, headers=H)
    assert "12/2025" not in client.get("/api/home/car/ledger/2026.csv", headers=H).text
