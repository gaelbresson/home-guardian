import time
from app import security

H = {"Origin": "http://hg.test"}

def setup_admin(c, name="alice", pw="motdepasse-solide"):
    code = c.hgauth.STARTUP_CODE
    r = c.post("/api/auth/setup", json={"code": code, "username": name, "password": pw}, headers=H)
    assert r.status_code == 200, r.text
    return pw

def enable_totp(c):
    r = c.post("/api/me/totp/setup", headers=H); assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert r.json()["qr_svg"].startswith("<?xml") or "<svg" in r.json()["qr_svg"]
    r = c.post("/api/me/totp/enable", json={"code": security.totp_now(secret)}, headers=H)
    assert r.status_code == 200, r.text
    assert len(r.json()["recovery_codes"]) == 8
    return secret, r.json()["recovery_codes"]

def test_state_and_setup(client):
    s = client.get("/api/auth/state").json()
    assert s["setup_needed"] and s["user"] is None
    assert client.post("/api/auth/setup", json={"code": "WRONG", "username": "x1", "password": "motdepasse-solide"}, headers=H).status_code == 403
    setup_admin(client)
    s = client.get("/api/auth/state").json()
    assert s["user"]["role"] == "admin" and s["user"]["mfa_setup_required"]
    # code à usage unique
    assert client.hgauth.STARTUP_CODE is None

def test_admin_must_enable_totp(client):
    setup_admin(client)
    r = client.get("/api/accounts"); assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_setup_required"
    enable_totp(client)
    assert client.get("/api/accounts").status_code == 200

def test_login_with_totp_and_recovery(client):
    pw = setup_admin(client)
    secret, codes = enable_totp(client)
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/accounts").status_code == 401
    r = client.post("/api/auth/login", json={"username": "ALICE", "password": pw}, headers=H)
    assert r.json() == {"mfa_required": True}
    r = client.post("/api/auth/login", json={"username": "alice", "password": pw, "code": "000000"}, headers=H)
    assert r.status_code == 401
    # code de secours, à usage unique
    r = client.post("/api/auth/login", json={"username": "alice", "password": pw, "code": codes[0]}, headers=H)
    assert r.status_code == 200, r.text
    assert client.get("/api/accounts").status_code == 200
    client.post("/api/auth/logout", headers=H)
    r = client.post("/api/auth/login", json={"username": "alice", "password": pw, "code": codes[0]}, headers=H)
    assert r.status_code == 401

def test_bad_password_rate_limit(client):
    setup_admin(client)
    for _ in range(6):
        client.post("/api/auth/login", json={"username": "alice", "password": "nope-nope-nope"}, headers=H)
    r = client.post("/api/auth/login", json={"username": "alice", "password": "motdepasse-solide"}, headers=H)
    assert r.status_code == 429

def test_origin_refused(client):
    r = client.post("/api/auth/login", json={"username": "a", "password": "b"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "origin_refused"

def test_invite_member_roles_and_sudo(client):
    setup_admin(client)
    secret, _ = enable_totp(client)
    # sudo valide quelques minutes après l'activation : invitation possible
    r = client.post("/api/accounts/invite", json={"role": "member"}, headers=H); assert r.status_code == 200, r.text
    code = r.json()["code"]
    # sudo expiré -> refus, puis ré-authentification par TOTP
    client.hgauth.db.run("UPDATE sessions SET sudo_until=0")
    r = client.post("/api/accounts/invite", json={"role": "member"}, headers=H)
    assert r.json()["detail"]["code"] == "sudo_required"
    time.sleep(0)  # le pas TOTP déjà utilisé est refusé (anti-rejeu) : attendre le pas suivant
    step_now = int(time.time() // 30)
    from app import db
    db.run("UPDATE users SET totp_last_step=?", (step_now - 1,))
    r = client.post("/api/auth/sudo", json={"code": security.totp_now(secret)}, headers=H); assert r.status_code == 200, r.text
    # inscription d'un membre
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        r = m.post("/api/auth/signup", json={"code": code, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        assert r.status_code == 200, r.text
        assert m.get("/api/auth/state").json()["user"]["role"] == "member"
        assert m.get("/api/accounts").status_code == 403          # réservé aux admins
        assert m.get("/api/events").status_code == 200            # membre : accès au fil
        # code d'invitation déjà utilisé
        assert m.post("/api/auth/signup", json={"code": code, "username": "x2", "password": "un-mot-de-passe"}, headers=H).status_code == 403
    users = client.get("/api/accounts").json()["users"]
    bob = next(u for u in users if u["username"] == "bob")
    assert client.put(f"/api/accounts/{bob['id']}/role", json={"role": "admin"}, headers=H).status_code == 200
    me = next(u for u in users if u["self"])
    assert client.delete(f"/api/accounts/{me['id']}", headers=H).json()["detail"]["code"] == "not_on_self"

def test_last_admin_protected(client):
    setup_admin(client); enable_totp(client)
    me = client.get("/api/accounts").json()["users"][0]
    r = client.put(f"/api/accounts/{me['id']}/role", json={"role": "member"}, headers=H)
    assert r.json()["detail"]["code"] == "last_admin"

def test_api_token(client):
    setup_admin(client); enable_totp(client)
    r = client.post("/api/me/tokens", json={"name": "script"}, headers=H); assert r.status_code == 200
    tok = r.json()["token"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as t:
        hb = {"Authorization": f"Bearer {tok}"}
        assert t.get("/api/events", headers=hb).status_code == 200
        assert t.get("/api/me/tokens", headers=hb).json()["detail"]["code"] == "not_with_token"
        assert t.post("/api/accounts/invite", json={"role": "member"}, headers=hb).json()["detail"]["code"] == "not_with_token"
        assert t.get("/api/events", headers={"Authorization": "Bearer hg_faux"}).status_code == 401

def test_password_change_kills_other_sessions(client):
    pw = setup_admin(client); secret, codes = enable_totp(client)
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as other:
        other.post("/api/auth/login", json={"username": "alice", "password": pw, "code": codes[1]}, headers=H)
        assert other.get("/api/accounts").status_code == 200
        r = client.post("/api/me/password", json={"current": pw, "new": "nouveau-mot-de-passe"}, headers=H)
        assert r.status_code == 200
        assert other.get("/api/accounts").status_code == 401
        assert client.get("/api/accounts").status_code == 200

def test_werkzeug_hash_compat():
    from werkzeug.security import generate_password_hash
    assert security.check_password(generate_password_hash("secret-home-hub"), "secret-home-hub")
    assert not security.check_password(generate_password_hash("secret-home-hub"), "autre")
    assert security.check_password(generate_password_hash("abc", method="pbkdf2:sha256"), "abc")

def test_secrets_encrypted(client):
    from app import db, security
    security.set_secret("x", "valeur-secrete")
    raw = db.one("SELECT value FROM secrets WHERE name='x'")["value"]
    assert "valeur" not in raw and security.get_secret("x") == "valeur-secrete"

def test_prefs_and_events(client):
    setup_admin(client); enable_totp(client)
    r = client.put("/api/me/prefs", json={"lang": "en", "theme": "dark", "accent": "teal"}, headers=H)
    assert r.json()["lang"] == "en"
    assert client.put("/api/me/prefs", json={"theme": "rainbow"}, headers=H).status_code == 400
    ev = client.get("/api/events").json()
    assert any(e["type"] == "system.started" for e in ev)
    assert client.get("/api/audit").json()[0]["action"] in ("account.mfa_enable", "auth.login", "account.create")


def test_static_files_revalidated(client):
    # sinon l'appli installée garde une ancienne interface des heures durant
    assert client.get("/static/js/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
