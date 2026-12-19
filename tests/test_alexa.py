import base64, importlib.util, json, time
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import pytest
from fake_tuya import FakeTuya
from test_auth import H, setup_admin, enable_totp
from test_home import make, wait, KEY

REDIRECT = "https://layla.amazon.com/api/skill/link/M2ABCDEFGHIJ"
BULB = {"20": {"code": "switch_led", "type": "Boolean", "values": {}},
        "22": {"code": "bright_value_v2", "type": "Integer", "values": {"min": 10, "max": 1000}}}


@pytest.fixture
def linked(client):
    setup_admin(client); enable_totp(client)
    creds = client.post("/api/alexa/credentials", headers=H).json()
    r = client.post("/api/alexa/oauth/approve", json={"redirect_uri": REDIRECT, "state": "xyz"}, headers=H).json()
    q = parse_qs(urlparse(r["redirect"]).query)
    assert q["state"] == ["xyz"] and r["redirect"].startswith(REDIRECT + "?")
    basic = base64.b64encode(f"{creds['client_id']}:{creds['client_secret']}".encode()).decode()
    tok = client.post("/api/alexa/oauth/token", content=f"grant_type=authorization_code&code={q['code'][0]}&redirect_uri={REDIRECT}",
                      headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"}).json()
    return {"creds": creds, "tok": tok, "basic": basic, "code": q["code"][0]}


def directive(ns, name, token, endpoint=None, payload=None):
    d = {"header": {"namespace": ns, "name": name, "messageId": "m1", "correlationToken": "corr-1", "payloadVersion": "3"},
         "payload": payload or {}}
    if endpoint:
        d["endpoint"] = {"scope": {"type": "BearerToken", "token": token}, "endpointId": endpoint}
    else:
        d["payload"] = {**(payload or {}), "scope": {"type": "BearerToken", "token": token}}
    return {"directive": d}


def send(client, linked, body, secret=None):
    return client.post("/api/alexa/directive", json=body,
                       headers={"X-HG-Lambda-Secret": linked["creds"]["lambda_secret"] if secret is None else secret}).json()


def test_authorize_redirects_and_rejects(client):
    setup_admin(client); enable_totp(client)
    assert client.get(f"/api/alexa/oauth/authorize?client_id=home-guardian-alexa&redirect_uri={REDIRECT}&state=s").status_code == 400  # pas encore configuré
    client.post("/api/alexa/credentials", headers=H)
    r = client.get(f"/api/alexa/oauth/authorize?client_id=home-guardian-alexa&redirect_uri={REDIRECT}&state=s&response_type=code",
                   headers={"X-Forwarded-Prefix": "/home-guardian"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/home-guardian/#/alexa-link?redirect_uri=https")
    for bad in ("https://evil.example/api/skill/link/x", "http://layla.amazon.com/api/skill/link/x", "https://layla.amazon.com/other"):
        assert client.get(f"/api/alexa/oauth/authorize?client_id=home-guardian-alexa&redirect_uri={bad}").status_code == 400
    assert client.post("/api/alexa/oauth/approve", json={"redirect_uri": "https://evil.example/x"}, headers=H).status_code == 400
    long_state = "Amas" + "eyJ2YWxpZGF0aW9uQ29kZSI6" * 60 + "_-%3D"          # le state réel d'Amazon fait ~1 100 caractères
    r = client.get("/api/alexa/oauth/authorize", params={"client_id": "home-guardian-alexa", "redirect_uri": REDIRECT,
                   "state": long_state, "response_type": "code"}, follow_redirects=False)
    from urllib.parse import urlsplit, parse_qs as pq
    assert pq(urlsplit(r.headers["location"].replace("#/alexa-link", "")).query)["state"] == [long_state]
    r = client.post("/api/alexa/oauth/approve", json={"redirect_uri": REDIRECT, "state": long_state}, headers=H)
    assert r.status_code == 200 and pq(urlsplit(r.json()["redirect"]).query)["state"] == [long_state]


def test_token_exchange_rules(client, linked):
    t = linked["tok"]
    assert t["token_type"] == "bearer" and t["expires_in"] == 3600 and t["access_token"] and t["refresh_token"]
    hdr = {"Authorization": f"Basic {linked['basic']}", "Content-Type": "application/x-www-form-urlencoded"}
    again = client.post("/api/alexa/oauth/token", content=f"grant_type=authorization_code&code={linked['code']}", headers=hdr)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"            # code à usage unique
    bad = client.post("/api/alexa/oauth/token", content="grant_type=refresh_token&refresh_token=x",
                      headers={"Authorization": "Basic " + base64.b64encode(b"home-guardian-alexa:wrong").decode()})
    assert bad.status_code == 401
    r = client.post("/api/alexa/oauth/token", content=f"grant_type=refresh_token&refresh_token={t['refresh_token']}", headers=hdr).json()
    assert r["access_token"] != t["access_token"]
    old = client.post("/api/alexa/oauth/token", content=f"grant_type=refresh_token&refresh_token={t['refresh_token']}", headers=hdr)
    assert old.status_code == 400                                                           # rotation
    # ces jetons n'ouvrent pas l'API générale
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as fresh:                   # sans cookie de session
        assert fresh.get("/api/devices", headers={"Authorization": f"Bearer {r['access_token']}"}).status_code == 401
        assert fresh.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                          headers={"Authorization": f"Bearer {r['access_token']}"}).status_code == 401


def test_discovery_power_brightness_scene(client, linked):
    from app.home import tuya, tuya_store as store
    sw = make("bf66666666666666666a", "Couloir")                    # 2 voies
    bulb = FakeTuya("bf66666666666666666b", KEY, {"20": False, "22": 500})
    store.load_keys([{"id": "bf66666666666666666b", "name": "Lampe salon", "key": KEY, "category": "dj", "mapping": BULB}])
    store.bind("bf66666666666666666b", None, "127.0.0.1", "3.3"); tuya.PORTS["bf66666666666666666b"] = bulb.port
    tok = linked["tok"]["access_token"]
    s = client.post("/api/home/scenes", json={"name": "Bonne nuit", "actions": [{"kind": "tuya", "id": "bf66666666666666666a", "dp": "1", "value": False}]}, headers=H).json()
    # secret du relais absent : refus
    r = send(client, linked, directive("Alexa.Discovery", "Discover", tok), secret="nope")
    assert r["event"]["payload"]["type"] == "INVALID_AUTHORIZATION_CREDENTIAL"
    r = send(client, linked, directive("Alexa.Discovery", "Discover", tok))
    assert r["event"]["header"]["name"] == "Discover.Response"
    eps = {e["friendlyName"]: e for e in r["event"]["payload"]["endpoints"]}
    assert {"Couloir 1", "Couloir 2", "Lampe salon", "Bonne nuit"} <= set(eps)
    assert eps["Lampe salon"]["displayCategories"] == ["LIGHT"] and eps["Couloir 1"]["displayCategories"] == ["SWITCH"]
    assert any(c["interface"] == "Alexa.BrightnessController" for c in eps["Lampe salon"]["capabilities"])
    assert eps["Bonne nuit"]["displayCategories"] == ["SCENE_TRIGGER"]
    # allumer la voie 2
    r = send(client, linked, directive("Alexa.PowerController", "TurnOn", tok, "tuya-bf66666666666666666a-2"))
    assert r["event"]["header"]["name"] == "Response" and r["event"]["header"]["correlationToken"] == "corr-1"
    assert wait(lambda: sw.dps["2"] is True)
    assert {"namespace": "Alexa.PowerController", "name": "powerState", "value": "ON"}.items() <= next(p for p in r["context"]["properties"] if p["name"] == "powerState").items()
    # luminosité 30 % : 10 + 990 × 0,3 = 307, et l'ampoule s'allume
    r = send(client, linked, directive("Alexa.BrightnessController", "SetBrightness", tok, "tuya-bf66666666666666666b-20", {"brightness": 30}))
    assert r["event"]["header"]["name"] == "Response"
    assert wait(lambda: bulb.dps["22"] == 307 and bulb.dps["20"] is True), bulb.dps
    rs = send(client, linked, directive("Alexa", "ReportState", tok, "tuya-bf66666666666666666b-20"))
    assert rs["event"]["header"]["name"] == "StateReport"
    # scène
    r = send(client, linked, directive("Alexa.SceneController", "Activate", tok, f"scene-{s['id']}"))
    assert r["event"]["header"]["name"] == "ActivationStarted"
    assert wait(lambda: sw.dps["1"] is False)
    # appareil inconnu, appareil exclu
    assert send(client, linked, directive("Alexa.PowerController", "TurnOn", tok, "tuya-zzz-1"))["event"]["payload"]["type"] == "NO_SUCH_ENDPOINT"
    client.put("/api/alexa/settings", json={"exclude": ["bf66666666666666666b"], "scenes": False}, headers=H)
    names = {e["friendlyName"] for e in send(client, linked, directive("Alexa.Discovery", "Discover", tok))["event"]["payload"]["endpoints"]}
    assert names == {"Couloir 1", "Couloir 2"}
    assert send(client, linked, directive("Alexa.PowerController", "TurnOn", tok, "tuya-bf66666666666666666b-20"))["event"]["payload"]["type"] == "NO_SUCH_ENDPOINT"
    sw.close(); bulb.close()


def test_accept_grant_expired_token_and_unlink(client, linked):
    from app import db
    tok = linked["tok"]["access_token"]
    body = {"directive": {"header": {"namespace": "Alexa.Authorization", "name": "AcceptGrant", "messageId": "m", "payloadVersion": "3"},
                          "payload": {"grant": {"type": "OAuth2.AuthorizationCode", "code": "c"}, "grantee": {"type": "BearerToken", "token": tok}}}}
    assert send(client, linked, body)["event"]["header"]["name"] == "AcceptGrant.Response"
    st = client.get("/api/alexa", headers=H).json()
    assert st["links"][0]["username"] == "alice" and st["last"]["directive"] == "Alexa.Authorization.AcceptGrant"
    db.run("UPDATE alexa_tokens SET access_expires=?", (db.now() - 1,))
    assert send(client, linked, directive("Alexa.Discovery", "Discover", tok))["event"]["payload"]["type"] == "INVALID_AUTHORIZATION_CREDENTIAL"
    client.delete(f"/api/alexa/links/{st['links'][0]['user_id']}", headers=H)
    assert client.get("/api/alexa", headers=H).json()["links"] == []


def test_lambda_relay_errors(monkeypatch):
    spec = importlib.util.spec_from_file_location("lam", Path(__file__).parent.parent / "app" / "alexa" / "lambda_function.py")
    ev = directive("Alexa.PowerController", "TurnOn", "t", "tuya-x-1")
    monkeypatch.delenv("HG_URL", raising=False)
    lam = importlib.util.module_from_spec(spec); spec.loader.exec_module(lam)
    assert lam.lambda_handler(ev, None)["event"]["payload"]["type"] == "INTERNAL_ERROR"
    monkeypatch.setenv("HG_URL", "https://127.0.0.1:9"); monkeypatch.setenv("HG_LAMBDA_SECRET", "s")
    lam = importlib.util.module_from_spec(spec); spec.loader.exec_module(lam)
    r = lam.lambda_handler(ev, None)["event"]
    assert r["payload"]["type"] == "ENDPOINT_UNREACHABLE" and r["header"]["correlationToken"] == "corr-1" and r["endpoint"]["endpointId"] == "tuya-x-1"
