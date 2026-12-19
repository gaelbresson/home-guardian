from test_auth import H, setup_admin, enable_totp


def test_ledger_monthly_cost_with_tariff_periods(client):
    setup_admin(client); enable_totp(client)
    from app.home import car
    assert car.price_for("2026-01") == 0.1952 and car.price_for("2026-02") == 0.1940 and car.price_for("2026-08") == 0.2001
    assert car.price_for("2020-01") is None
    for m, k in (("2026-01", 100), ("2026-02", 50), ("2026-08", 10)):
        assert client.put(f"/api/home/car/ledger/{m}", json={"count": 2, "kwh": k}, headers=H).status_code == 200
    y = {y["end_year"]: y for y in client.get("/api/home/car/ledger", headers=H).json()["years"]}[2026]
    rows = {r["month"]: r for r in y["months"]}
    assert rows["2026-01"]["cost"] == 19.52 and rows["2026-02"]["cost"] == 9.70 and rows["2026-08"]["cost"] == 2.0
    assert rows["2026-03"]["cost"] is None and rows["2026-03"]["price"] == 0.1940
    assert y["total_cost"] == round(19.52 + 9.70 + 2.001, 2)
    # nouveau barème saisi dans l'appli, puis retiré
    r = client.put("/api/home/car/ledger/prices/2026-08", json={"price": 0.21}, headers=H).json()
    assert next(m for m in next(x for x in r["years"] if x["end_year"] == 2026)["months"] if m["month"] == "2026-08")["cost"] == 2.1
    assert any(p["from"] == "2026-08" and p["source"] == "manual" for p in r["prices"])
    client.put("/api/home/car/ledger/prices/2026-08", json={"price": None}, headers=H)
    assert car.price_for("2026-08") == 0.2001
    assert client.put("/api/home/car/ledger/prices/2026-13", json={"price": 0.2}, headers=H).status_code == 400
    # au-delà de la prochaine révision connue (février 2027) : prix signalé « à confirmer »
    client.put("/api/home/car/ledger/2027-03", json={"count": 1, "kwh": 10}, headers=H)
    y27 = {y["end_year"]: y for y in client.get("/api/home/car/ledger", headers=H).json()["years"]}[2027]
    r27 = {r["month"]: r for r in y27["months"]}
    assert r27["2027-03"]["price_stale"] and not r27["2026-12"]["price_stale"]

    csv = client.get("/api/home/car/ledger/2026.csv", headers=H).text.splitlines()
    assert csv[0] == "mois,Nombre de charges,Energie(Kwh),Prix kWh (EUR TTC),Cout (EUR TTC)"
    assert "01/2026,2,100.00,0.1952,19.52" in csv and "02/2026,2,50.00,0.1940,9.70" in csv


def test_ledger_paid_and_balance(client):
    setup_admin(client); enable_totp(client)
    client.put("/api/home/car/ledger/2026-01", json={"count": 2, "kwh": 100}, headers=H)       # 19,52 €
    r = client.put("/api/home/car/ledger/paid-year/2026", json={"amount": 15}, headers=H).json()
    y = next(x for x in r["years"] if x["end_year"] == 2026)
    assert y["total_paid"] == 180 and y["balance"] == round(19.52 - 180, 2)
    r = client.put("/api/home/car/ledger/paid/2026-01", json={"amount": 20}, headers=H).json()
    client.put("/api/home/car/ledger/paid-year/2026", json={"amount": 10}, headers=H)            # mois déjà saisis : gardés
    y = next(x for x in client.get("/api/home/car/ledger", headers=H).json()["years"] if x["end_year"] == 2026)
    assert {m["month"]: m["paid"] for m in y["months"]}["2026-01"] == 20 and y["total_paid"] == 20 + 11 * 15
    client.put("/api/home/car/ledger/paid/2026-01", json={"amount": None}, headers=H)
    y = next(x for x in client.get("/api/home/car/ledger", headers=H).json()["years"] if x["end_year"] == 2026)
    assert y["total_paid"] == 165 and y["months"][1]["paid"] is None
    assert client.put("/api/home/car/ledger/paid/2026-13", json={"amount": 1}, headers=H).status_code == 400


def test_ledger_pdf_report(client):
    setup_admin(client); enable_totp(client)
    client.put("/api/home/car/ledger/2026-01", json={"count": 2, "kwh": 100}, headers=H)
    client.put("/api/home/car/ledger/paid/2026-01", json={"amount": 15}, headers=H)
    assert client.put("/api/home/car/ledger/header", json={"header": "Lot 12"}, headers=H).json()["header"] == "Lot 12"
    r = client.get("/api/home/car/ledger/2026.pdf", headers=H)
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "releve-recharges-2025-2026.pdf" in r.headers["content-disposition"]
    assert client.get("/api/home/car/ledger/1999.pdf", headers=H).status_code == 404


def test_ledger_report_month_range(client):
    setup_admin(client); enable_totp(client)
    from app.home import car
    for m, k in (("2025-12", 50), ("2026-01", 100), ("2026-11", 10)):
        client.put(f"/api/home/car/ledger/{m}", json={"count": 1, "kwh": k}, headers=H)
        client.put(f"/api/home/car/ledger/paid/{m}", json={"amount": 10}, headers=H)
    y = next(x for x in car.ledger()["years"] if x["end_year"] == 2026)
    sel = car.select(y, "2026-01", "2026-11")
    assert len(sel["months"]) == 11 and sel["months"][0]["month"] == "2026-01" and sel["partial_range"]
    assert sel["total_kwh"] == 110 and sel["total_paid"] == 20 and sel["total_cost"] == round(19.52 + 2.001, 2)
    csv = client.get("/api/home/car/ledger/2026.csv?start=2026-01&end=2026-11", headers=H).text
    assert "12/2025" not in csv and "01/2026" in csv
    r = client.get("/api/home/car/ledger/2026.pdf?start=2026-01&end=2026-11", headers=H)
    assert r.status_code == 200 and "2026-01_2026-11" in r.headers["content-disposition"]
    assert client.get("/api/home/car/ledger/2026.pdf?start=2026-13", headers=H).status_code == 422
    assert client.get("/api/home/car/ledger/2026.pdf?start=2027-01", headers=H).status_code == 404
