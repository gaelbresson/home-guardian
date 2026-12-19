import json, os, time
from pathlib import Path
import pytest
from test_auth import H, setup_admin, enable_totp
from test_devices import host

FAKE = str(Path(__file__).parent / "fake_claude.py")


@pytest.fixture
def ai(client, tmp_path, monkeypatch):
    from app import security
    setup_admin(client); enable_totp(client)
    monkeypatch.setenv("HG_CLAUDE_BIN", FAKE)
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(tmp_path / "util"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    security.set_secret("claude_oauth_token", "sk-ant-oat01-test")
    calls = lambda: [json.loads(l) for l in open(tmp_path / "calls.jsonl")] if (tmp_path / "calls.jsonl").exists() else []
    return {"calls": calls, "tmp": tmp_path}


def test_chat_resume_flags_and_measured_share(client, ai):
    cid = client.post("/api/assistant/chats", headers=H).json()["id"]
    r = client.post(f"/api/assistant/chats/{cid}/ask", json={"text": "Tout va bien ?"}, headers=H).json()
    assert r["message"]["text"].startswith("Tout va bien") and r["message"]["tools"] == ["get_overview"]
    c = ai["calls"]()[0]
    a = c["args"]
    assert c["prompt"] == "Tout va bien ?" and c["token"] == "sk-ant-oat01-test"
    assert a[a.index("--tools") + 1] == "" and "--strict-mcp-config" in a and a[a.index("--allowedTools") + 1] == "mcp__hg__*"
    assert a[a.index("--permission-mode") + 1] == "dontAsk" and "--max-budget-usd" in a and "--resume" not in a
    mcp = json.loads(a[a.index("--mcp-config") + 1])["mcpServers"]["hg"]
    assert mcp["url"].endswith("/api/mcp") and mcp["headers"]["Authorization"].startswith("Bearer hg_ai_")
    # première requête : pas de référence « avant » → part estimée d'après le coût (0,04 $ × 100/5 = 0,8)
    assert r["budget"]["used"] == pytest.approx(0.8) and r["measured"] is False
    r2 = client.post(f"/api/assistant/chats/{cid}/ask", json={"text": "Et le Wi-Fi ?"}, headers=H).json()
    a2 = ai["calls"]()[1]["args"]
    assert a2[a2.index("--resume") + 1]                         # la conversation reprend la même session
    assert r2["measured"] is True and r2["budget"]["used"] == pytest.approx(0.8 + 2.5)   # hausse mesurée : 2,5 points
    assert r2["budget"]["account_util"] == pytest.approx(15.0)
    msgs = client.get(f"/api/assistant/chats/{cid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]


def test_budget_limit_refuses(client, ai, monkeypatch):
    from app import db
    from app.assistant import budget
    monkeypatch.setenv("FAKE_CLAUDE_STEP", "9")
    cid = client.post("/api/assistant/chats", headers=H).json()["id"]
    codes = []
    for i in range(5):
        r = client.post(f"/api/assistant/chats/{cid}/ask", json={"text": f"q{i}"}, headers=H)
        codes.append(r.status_code)
        if r.status_code == 429:
            assert r.json()["detail"]["code"] == "ai_budget_exhausted"
            break
    assert codes[-1] == 429 and len(ai["calls"]()) == len(codes) - 1          # refusé avant de lancer Claude
    assert budget.used() >= 20
    # la limite se règle (5 à 50 %) et la fraction 0-1 est comprise
    assert budget.norm(0.42) == 42.0 and budget.norm(42) == 42.0


def test_cost_fallback_learns_ratio(client, ai, monkeypatch):
    from app.assistant import budget
    monkeypatch.setenv("FAKE_CLAUDE_COST", "0.10")
    cid = client.post("/api/assistant/chats", headers=H).json()["id"]
    for i in range(4):
        client.post(f"/api/assistant/chats/{cid}/ask", json={"text": f"q{i}"}, headers=H)
    ratio, learned = budget.pct_per_usd()
    assert learned and ratio == pytest.approx(25.0)                 # 2,5 points pour 0,10 $
    monkeypatch.setenv("FAKE_CLAUDE_NO_RATE", "1")
    before = budget.used()
    r = client.post(f"/api/assistant/chats/{cid}/ask", json={"text": "sans mesure"}, headers=H).json()
    assert r["measured"] is False and budget.used() - before == pytest.approx(2.5)


def test_member_chat_and_config_admin_only(client, ai):
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        st = m.get("/api/assistant").json()
        assert st["configured"] and "settings" not in st
        cid = m.post("/api/assistant/chats", headers=H).json()["id"]
        assert m.post(f"/api/assistant/chats/{cid}/ask", json={"text": "Qui est là ?"}, headers=H).status_code == 200
        assert m.put("/api/assistant/config", json={"limit": 50}, headers=H).status_code == 403
        assert client.get(f"/api/assistant/chats/{cid}").status_code == 404           # conversations privées
    r = client.put("/api/assistant/config", json={"limit": 30, "model": "haiku"}, headers=H).json()
    assert r["settings"]["limit"] == 30 and r["budget"]["limit"] == 30
    assert client.put("/api/assistant/config", json={"limit": 80}, headers=H).status_code == 422


def _rpc(c, tok, method, params=None, mid=1):
    return c.post("/api/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}},
                  headers={"Authorization": f"Bearer {tok}"})


def test_mcp_tools_roles_and_proposal(client):
    from app.devices import registry
    from app.auto import engine
    from app.auto.engine import Engine
    setup_admin(client); enable_totp(client)
    registry.sync_inventory([host("de:ad:00:00:00:21", "Tablette", "192.168.1.21")])
    client.app.state.engine = Engine(client.app.state.freebox, client.app.state.tuya, client.app.state.checkup, None)
    tok = client.post("/api/me/tokens", json={"name": "claude"}, headers=H).json()["token"]
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=H).status_code == 401   # cookie refusé
    init = _rpc(client, tok, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert init["serverInfo"]["name"] == "home-guardian" and "propose_action" in init["instructions"]
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={"Authorization": f"Bearer {tok}"}).status_code == 202
    names = {t["name"] for t in _rpc(client, tok, "tools/list").json()["result"]["tools"]}
    assert {"get_overview", "propose_action", "list_rules", "switch_home_device"} <= names
    ov = json.loads(_rpc(client, tok, "tools/call", {"name": "get_overview", "arguments": {}}).json()["result"]["content"][0]["text"])
    assert ov["devices"]["total"] == 1 and "pending_decisions" in ov
    r = _rpc(client, tok, "tools/call", {"name": "propose_action", "arguments": {"action": "block_device", "device": "tablette", "reason": "inconnue"}}).json()["result"]
    assert not r["isError"], r
    d = engine.decisions(5, ("pending",))[0]
    assert d["rule_name"].startswith("Assistant") and d["context"]["device"] == "de:ad:00:00:00:21"
    assert registry.get("de:ad:00:00:00:21")["trust"] == "unknown"            # rien n'est fait sans confirmation
    bad = _rpc(client, tok, "tools/call", {"name": "get_device", "arguments": {"device": "zzz"}}).json()["result"]
    assert bad["isError"] and "not found" in bad["content"][0]["text"]
    assert _rpc(client, tok, "nope").json()["error"]["code"] == -32601
    # un membre n'a ni les outils d'administration ni les appareils masqués
    inv = client.post("/api/accounts/invite", json={"role": "member"}, headers=H).json()["code"]
    from fastapi.testclient import TestClient
    from app import main
    from app import db
    db.run("UPDATE devices SET hidden=1 WHERE mac='de:ad:00:00:00:21'")
    with TestClient(main.app, base_url="http://hg.test") as m:
        m.post("/api/auth/signup", json={"code": inv, "username": "bob", "password": "un-mot-de-passe"}, headers=H)
        m.post("/api/auth/sudo", json={"password": "un-mot-de-passe"}, headers=H)
        mt = m.post("/api/me/tokens", json={"name": "c"}, headers=H).json()["token"]
        mn = {t["name"] for t in _rpc(m, mt, "tools/list").json()["result"]["tools"]}
        assert "propose_action" not in mn and "list_rules" not in mn and "switch_home_device" in mn
        r = _rpc(m, mt, "tools/call", {"name": "propose_action", "arguments": {"action": "block_device", "device": "x", "reason": "y"}}).json()["result"]
        assert r["isError"]


def test_internal_token_lifecycle(client):
    from app import db
    from app.assistant import claude
    setup_admin(client); enable_totp(client)
    uid = db.one("SELECT id FROM users")["id"]
    t = claude.mint(uid)
    assert _rpc(client, t, "tools/list").status_code == 200
    claude.revoke(t)
    assert _rpc(client, t, "tools/list").status_code == 401


def test_weekly_report_plain_and_ai(client, ai, monkeypatch):
    from app import security
    from app.devices import registry
    registry.sync_inventory([]); registry.upsert_host(host("de:ad:00:00:00:31", "Console", "192.168.1.31"), True)
    security.set_secret("claude_oauth_token", None)
    r = client.post("/api/assistant/reports", json={}, headers=H).json()["report"]
    assert not r["by_ai"] and "Semaine du" in r["text"] and "Console" in r["text"]
    security.set_secret("claude_oauth_token", "sk-ant-oat01-test")
    r = client.post("/api/assistant/reports", json={}, headers=H).json()["report"]
    assert r["by_ai"]
    c = ai["calls"]()[-1]
    assert "--allowedTools" not in c["args"] and "--no-session-persistence" in c["args"] and '"new_devices"' in c["prompt"]
    assert len(client.get("/api/assistant/reports").json()["reports"]) == 2
