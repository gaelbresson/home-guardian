import asyncio, hashlib, hmac, json
import httpx, pytest, websockets
from websockets.asyncio.server import serve

class MockBox:
    """Freebox simulée : REST via httpx.MockTransport, WebSocket via un vrai serveur local."""
    def __init__(self):
        self.app_token = "APPTOKEN"
        self.track_status = "pending"
        self.sessions = set()
        self.challenge = "chal-1"
        self.hosts = [{"l2ident": {"id": "aa:bb:cc:00:00:01", "type": "mac_address"}, "primary_name": "PC",
                       "reachable": True, "active": True, "l3connectivities": [{"addr": "192.168.1.20", "af": "ipv4"}]}]
        self.ws_clients = []
        self.registered = None

    def handler(self, request: httpx.Request):
        p = request.url.path
        ok = lambda r: httpx.Response(200, json={"success": True, "result": r})
        err = lambda c: httpx.Response(403, json={"success": False, "error_code": c, "msg": c})
        if p == "/api_version":
            return httpx.Response(200, json={"api_version": "16.1", "api_base_url": "/api/", "box_model_name": "Freebox v7 (r1)", "device_type": "FreeboxServer7,1"})
        p = p.replace("/api/v16", "")
        if p == "/login/authorize/" and request.method == "POST":
            return ok({"app_token": self.app_token, "track_id": 7})
        if p == "/login/authorize/7":
            return ok({"status": self.track_status})
        if p == "/login/":
            return ok({"challenge": self.challenge})
        if p == "/login/session/":
            body = json.loads(request.content)
            expected = hmac.new(self.app_token.encode(), self.challenge.encode(), hashlib.sha1).hexdigest()
            if body["password"] != expected:
                return err("invalid_token")
            tok = f"S{len(self.sessions)}"; self.sessions.add(tok)
            return ok({"session_token": tok, "permissions": {"settings": True}})
        if request.headers.get("X-Fbx-App-Auth") not in self.sessions:
            return err("auth_required")
        if p == "/lan/browser/interfaces/":
            return ok([{"name": "pub"}])
        if p == "/lan/browser/pub/":
            return ok(self.hosts)
        if p == "/wifi/ap/":
            return ok([])
        return ok({})

    async def ws_handler(self, ws):
        assert ws.request.headers.get("X-Fbx-App-Auth") in self.sessions
        msg = json.loads(await ws.recv())
        self.registered = msg
        await ws.send(json.dumps({"action": "register", "success": True}))
        self.ws_clients.append(ws)
        await ws.wait_closed()

@pytest.mark.asyncio
async def test_pair_login_realtime(client):
    from app import events, security
    from app.freebox.client import Freebox
    box = MockBox()
    async with serve(box.ws_handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        fb = Freebox(f"http://127.0.0.1:{port}")
        fb.http = httpx.AsyncClient(transport=httpx.MockTransport(box.handler))
        from app.devices.service import DeviceService
        DeviceService(fb)   # branche le registre sur les rappels de la box
        events.bind_loop(asyncio.get_running_loop())
        received = []
        async def on_dev(e): received.append(e)
        events.subscribe("device.", on_dev)

        # 1. association
        assert await fb.pair_start() == "pending"
        box.track_status = "granted"
        for _ in range(50):
            await asyncio.sleep(0.1)
            if security.get_secret("freebox_app_token"): break
        assert security.get_secret("freebox_app_token") == "APPTOKEN"

        # 2. supervision : session + inventaire + WebSocket
        await fb.start()
        for _ in range(50):
            await asyncio.sleep(0.1)
            if box.ws_clients: break
        assert fb.state == "connected" and fb.ws_connected
        assert box.registered == {"action": "register", "events": ["lan_host_l3addr_reachable", "lan_host_l3addr_unreachable"]}

        # 3. notification temps réel : départ puis arrivée d'un appareil
        ws = box.ws_clients[0]
        await ws.send(json.dumps({"action": "notification", "success": True, "source": "lan_host",
                                  "event": "lan_host_l3addr_unreachable", "result": box.hosts[0]}))
        new = {"l2ident": {"id": "de:ad:be:ef:00:02"}, "primary_name": "Inconnu", "vendor_name": "Espressif",
               "l3connectivities": [{"addr": "192.168.1.66", "af": "ipv4"}]}
        await ws.send(json.dumps({"action": "notification", "success": True, "source": "lan_host",
                                  "event": "lan_host_l3addr_reachable", "result": new}))
        for _ in range(30):
            await asyncio.sleep(0.05)
            if len(received) >= 2: break
        assert [(e["type"], e["device"]) for e in received] == [
            ("device.unreachable", "aa:bb:cc:00:00:01"), ("device.new", "de:ad:be:ef:00:02")]
        assert received[1]["data"]["ip"] == "192.168.1.66" and received[1]["data"]["via"] == "realtime"

        # 4. session expirée côté box : renouvelée automatiquement
        box.sessions.clear()
        hosts = await fb.lan_hosts()
        assert hosts and fb.session_token in box.sessions

        # 5. coupure du WebSocket : statut mis à jour, reconnexion ensuite
        await ws.close()
        for _ in range(40):
            await asyncio.sleep(0.1)
            if len(box.ws_clients) >= 2: break
        assert len(box.ws_clients) >= 2 and fb.ws_connected
        await fb.stop()
