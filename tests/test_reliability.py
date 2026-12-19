import asyncio, json, time
from test_auth import H, setup_admin, enable_totp


class FakeFS:
    """Disque de Freebox simulé : ls / mkdir / rm / upload / download."""
    def __init__(self):
        self.state, self.permissions = "connected", {"explorer": True}
        self.dirs = {"/", "/Disque 1"}
        self.files = {}

    async def ls(self, path="/"):
        path = path.rstrip("/") or "/"
        if path not in self.dirs:
            from app.freebox.client import FreeboxError
            raise FreeboxError("introuvable", "path_not_found")
        pre = "" if path == "/" else path
        out = [{"name": d.rsplit("/", 1)[1], "path": d, "type": "dir", "size": 0} for d in self.dirs
               if d != "/" and d.rsplit("/", 1)[0] == pre]
        out += [{"name": f.rsplit("/", 1)[1], "path": f, "type": "file", "size": len(b)} for f, b in self.files.items()
                if f.rsplit("/", 1)[0] == pre]
        return out

    async def mkdir(self, parent, name):
        self.dirs.add((parent.rstrip("/") + "/" + name).replace("//", "/"))

    async def rm(self, paths):
        for p in paths:
            self.files.pop(p, None)

    async def upload(self, dirname, filename, data):
        self.files[f"{dirname}/{filename}"] = data

    async def download(self, path, limit=0):
        return self.files[path]


def fake_fb(client):
    fs = FakeFS()
    app_fb = client.app.state.freebox
    for k in ("ls", "mkdir", "rm", "upload", "download"):
        setattr(app_fb, k, getattr(fs, k))
    app_fb.state, app_fb.permissions = "connected", {"explorer": True}
    return fs


# ------------------------------------------------------------------ sauvegarde
def test_backup_pack_roundtrip_and_wrong_key(client):
    setup_admin(client)
    from app.reliability import backup
    from app import db
    blob = backup.pack(backup.snapshot_bytes())
    assert blob.startswith(b"HGBAK1 ") and b"alice" not in blob          # chiffré
    head, raw = backup.unpack(blob)
    assert head["schema"] == len(db.MIGRATIONS) and raw.startswith(b"SQLite format 3")
    from cryptography.fernet import Fernet
    from app import security
    keep = security._fernet
    security._fernet = Fernet(Fernet.generate_key())
    try:
        try:
            backup.unpack(blob); assert False
        except backup.BackupError as e:
            assert str(e) == "backup_wrong_key"
    finally:
        security._fernet = keep
    for bad in (b"n'importe quoi", b"HGBAK1 {}\nxxx"):
        try:
            backup.unpack(bad); assert False
        except backup.BackupError as e:
            assert str(e) in ("backup_invalid", "backup_wrong_key")


def test_backup_api_run_rotate_and_folders(client):
    setup_admin(client); enable_totp(client)
    fs = fake_fb(client)
    st = client.get("/api/backup", headers=H).json()
    assert st["settings"]["enabled"] is False and st["permission"] is True
    assert client.get("/api/backup/folders?path=/", headers=H).json()["dirs"] == ["Disque 1"]
    assert client.put("/api/backup/settings", json={"enabled": True, "folder": "relatif", "hour": 3, "keep": 2}, headers=H).status_code == 400
    r = client.put("/api/backup/settings", json={"enabled": True, "folder": "/Disque 1/hg", "hour": 3, "keep": 2}, headers=H).json()
    assert r["enabled"] and r["folder"] == "/Disque 1/hg"
    # trois sauvegardes à des minutes différentes : la rotation n'en garde que deux
    from app.reliability import backup
    names = ["home-guardian-20261201-0300.hgbak", "home-guardian-20261202-0300.hgbak", "home-guardian-20261203-0300.hgbak"]
    for n in names:
        backup.file_name = lambda ts=None, n=n: n
        out = client.post("/api/backup/run", headers=H).json()
        assert out["status"] == "ok", out
    assert "/Disque 1/hg" in fs.dirs
    assert sorted(f.rsplit("/", 1)[1] for f in fs.files) == names[1:]
    st = client.get("/api/backup", headers=H).json()
    assert [f["name"] for f in st["remote"]] == names[:0:-1] and st["last_ok"]["status"] == "ok"
    # téléchargement : le fichier chiffré tel quel
    d = client.get(f"/api/backup/file/{names[2]}", headers=H)
    assert d.status_code == 200 and d.content.startswith(b"HGBAK1 ")
    assert client.get("/api/backup/file/..%2Fetc", headers=H).status_code in (400, 404)
    # Freebox absente : échec noté, événement « backup.failed »
    client.app.state.freebox.state = "offline"
    out = client.post("/api/backup/run", headers=H).json()
    assert out["status"] == "failed" and out["error"] == "backup_freebox_unreachable"
    from app import db
    assert db.one("SELECT COUNT(*) AS n FROM events WHERE type='backup.failed'")["n"] == 1


def test_restore_prepares_and_swaps_on_reopen(client):
    setup_admin(client); enable_totp(client)
    from app import db, config
    from app.reliability import backup
    blob = backup.pack(backup.snapshot_bytes())
    db.set_setting("marqueur", "après la sauvegarde")
    # refus : fichier invalide, et restauration réservée aux administrateurs ré-authentifiés
    assert client.post("/api/backup/restore-file", content=b"pas une sauvegarde", headers=H).json()["detail"]["code"] == "backup_invalid"
    r = client.post("/api/backup/restore-file", content=blob, headers={**H, "Content-Type": "application/octet-stream"})
    assert r.status_code == 200 and r.json()["restarting"], r.text
    assert (config.DATA_DIR / "home-guardian.db.restore").exists()
    # au redémarrage : la base restaurée remplace l'actuelle, gardée à côté
    db.close(); db.connect()
    assert db.get_setting("marqueur") is None
    assert list(config.DATA_DIR.glob("home-guardian.db.before-restore-*"))
    assert not (config.DATA_DIR / "home-guardian.db.restore").exists()


# ------------------------------------------------------------------ coupures
class FakeProbe:
    ping = 12.0
    mbps = 900.0
    @classmethod
    def internet(cls): return cls.ping
    @classmethod
    def speed(cls): return cls.mbps


class FB:
    state = "connected"
    wan = "up"
    async def get(self, path): return {"state": self.wan}


def test_outage_open_close_and_journal(client):
    setup_admin(client); enable_totp(client)
    from app import db
    from app.reliability.outages import Monitor, journal, to_csv
    fb = FB(); m = Monitor(fb, FakeProbe)
    run = lambda ts: asyncio.run(m.tick(ts))
    t0 = db.now() - 3600
    assert run(t0) == "ok"
    FakeProbe.ping = None; fb.wan = "down"
    assert run(t0 + 30) == "wan_down"
    assert db.one("SELECT COUNT(*) AS n FROM outages")["n"] == 0          # un seul relevé : pas encore une coupure
    run(t0 + 60)
    o = db.one("SELECT * FROM outages")
    assert o["began"] == t0 + 30 and o["ended"] is None and o["kind"] == "wan_down"
    run(t0 + 90)
    FakeProbe.ping = 15.0; fb.wan = "up"
    run(t0 + 300); assert db.one("SELECT ended FROM outages")["ended"] is None   # un seul bon relevé
    run(t0 + 330)
    o = db.one("SELECT * FROM outages")
    assert o["ended"] == t0 + 300
    ev = db.one("SELECT data FROM events WHERE type='network.restored'")
    assert json.loads(ev["data"])["duration"] == 270
    # Internet injoignable alors que la ligne est montée
    FakeProbe.ping = None
    run(t0 + 600); run(t0 + 630)
    assert db.one("SELECT kind FROM outages ORDER BY id DESC LIMIT 1")["kind"] == "no_internet"
    # l'appli s'arrête pendant la coupure : close au dernier relevé, marquée « interrompue »
    Monitor(fb, FakeProbe).recover()
    last = db.one("SELECT * FROM outages ORDER BY id DESC LIMIT 1")
    assert last["ended"] == t0 + 630 and json.loads(last["detail"])["note"] == "interrupted"
    FakeProbe.ping = 12.0
    j = journal(30)
    assert j["count"] == 2 and j["down_seconds"] == 270 + 30 and 99.9 < j["availability"] < 100
    csv = to_csv(30, "fr")
    assert "ligne coupée" in csv and "Internet injoignable" in csv
    r = client.get("/api/network/outages?days=7", headers=H).json()
    assert r["count"] == 2 and r["settings"]["speed_every_h"] == 2
    c = client.get("/api/network/outages.csv", headers=H)
    assert c.status_code == 200 and "text/csv" in c.headers["content-type"]


def test_speed_drop_needs_confirmation(client):
    setup_admin(client)
    from app import db
    from app.reliability.outages import Monitor
    m = Monitor(FB(), FakeProbe)
    now = db.now()
    for i in range(6):
        db.run("INSERT INTO speed_samples(ts, mbps, slow) VALUES(?,?,0)", (now - 86400 + i * 3600, 900 + i))
    FakeProbe.mbps = 120.0
    r1 = asyncio.run(m.sample(now))
    assert r1["slow"] is False and m.slow_pending == now               # à confirmer 10 min plus tard
    r2 = asyncio.run(m.sample(now + 600))
    assert r2["slow"] is True and m.slow_pending is None
    assert db.one("SELECT COUNT(*) AS n FROM events WHERE type='network.slow'")["n"] == 1
    FakeProbe.mbps = 900.0


# ------------------------------------------------------------------ auto-surveillance
def test_health_detects_and_recovers(client):
    setup_admin(client); enable_totp(client)
    fake_fb(client)
    from app import db
    h = client.app.state.health
    v = h.run()
    assert v["status"] == "ok", v
    # sauvegarde activée mais jamais réussie depuis 2 jours
    db.set_setting("backup", {"enabled": True, "folder": "/Disque 1/hg", "hour": 3, "keep": 14})
    db.set_setting("backup_enabled_at", db.now() - 2 * 86400)
    v = h.run()
    b = next(c for c in v["checks"] if c["id"] == "backup")
    assert b["status"] == "fail" and b["code"] == "stale"
    evs = db.q("SELECT data FROM events WHERE type='system.health'")
    assert len(evs) == 1 and json.loads(evs[0]["data"])["check"] == "backup"
    h.run(); assert len(db.q("SELECT id FROM events WHERE type='system.health'")) == 1     # pas de répétition
    db.run("INSERT INTO backups(ts, trigger, status, name) VALUES(?, 'auto', 'ok', 'x')", (db.now(),))
    h.run()
    last = json.loads(db.q("SELECT data FROM events WHERE type='system.health' ORDER BY id DESC LIMIT 1")[0]["data"])
    assert last["code"] == "recovered"
    from app.auto import i18n
    assert i18n.event_text({"type": "system.health", "data": last}, "fr") == "Sauvegarde : de nouveau normal"
    # Freebox désassociée : immédiat
    client.app.state.freebox.state = "unpaired"
    v = h.run()
    assert next(c for c in v["checks"] if c["id"] == "freebox")["status"] == "fail"
    assert client.get("/api/system/health", headers=H).json()["status"] == "fail"


def test_new_rule_templates_seeded_on_existing_install(client):
    setup_admin(client)
    from app import db
    from app.auto import engine
    assert engine.seed_templates() == len(engine.TEMPLATES)
    types = [r["trigger"]["type"] for r in engine.all_rules()]
    for t in ("network.restored", "network.slow", "system.health", "backup.failed"):
        assert t in types
    # installation du lot 5 : seules les nouvelles règles sont ajoutées, une seule fois
    db.run("DELETE FROM rules")
    db.run("DELETE FROM settings WHERE key='rules_seeded_templates'")
    assert engine.seed_templates() == len(engine.TEMPLATES) - len(engine.LOT5_TEMPLATES)
    assert engine.seed_templates() == 0


def test_freebox_ws_upload_protocol():
    """Le client parle le protocole d'upload WebSocket de Freebox OS (simulé ici)."""
    import base64, websockets
    from app.freebox.client import Freebox, FreeboxError
    got = {}

    async def handler(ws):
        got["auth"] = ws.request.headers.get("X-Fbx-App-Auth")
        start = json.loads(await ws.recv())
        got["start"] = start
        if start["filename"] == "refus.hgbak":
            await ws.send(json.dumps({"action": "upload_start", "success": False, "error_code": "access_denied", "msg": "Write permission denied"}))
            return
        await ws.send(json.dumps({"action": "upload_start", "success": True, "request_id": 1}))
        data = b""
        while True:
            m = await ws.recv()
            if isinstance(m, bytes):
                data += m
                await ws.send(json.dumps({"action": "upload_data", "success": True, "result": {"total_len": len(data)}}))
            else:
                assert json.loads(m)["action"] == "upload_finalize"
                got["data"] = data
                await ws.send(json.dumps({"action": "upload_finalize", "success": True, "result": {"complete": True}}))
                return

    async def main():
        async with websockets.serve(handler, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            fb = Freebox(f"http://127.0.0.1:{port}")
            fb.base, fb.session_token = f"http://127.0.0.1:{port}/api/v8", "jeton"
            payload = b"x" * (1024 * 1024 + 17)
            await fb.upload("/Disque 1/hg", "a.hgbak", payload, chunk=256 * 1024)
            assert got["data"] == payload and got["auth"] == "jeton"
            assert base64.b64decode(got["start"]["dirname"]).decode() == "/Disque 1/hg" and got["start"]["force"] == "overwrite"
            try:
                await fb.upload("/Disque 1/hg", "refus.hgbak", b"x")
                assert False
            except FreeboxError as e:
                assert e.code == "access_denied"
            await fb.http.aclose()
    asyncio.run(main())
