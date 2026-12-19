"""Client unique de l'API Freebox OS : association, session, requêtes, temps réel.

- Une seule association (« home-guardian ») et une session partagée par toute l'application.
- Session renouvelée automatiquement quand la box la refuse (expiration, redémarrage).
- WebSocket d'événements (API ≥ 8.2) : arrivée / départ des appareils en temps réel.
  En cas de coupure, reconnexion progressive ; en attendant, interrogation périodique
  de la liste des appareils pour ne rien manquer.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time

import httpx
import websockets

from .. import config, events, security

log = logging.getLogger("hg.freebox")

APP_ID = "fr.homeguardian.local"
APP_NAME = "home-guardian"
APP_VERSION = "1.0"
TOKEN_SECRET = "freebox_app_token"
WS_EVENTS = ["lan_host_l3addr_reachable", "lan_host_l3addr_unreachable"]
POLL_FALLBACK_S = 60


class FreeboxError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class Freebox:
    def __init__(self, url=None):
        self.url = (url or config.FREEBOX_URL).rstrip("/")
        self.http = httpx.AsyncClient(timeout=15, verify=False)
        self.base = None            # ex. http://192.168.1.254/api/v16
        self.info = {}              # réponse de /api_version
        self.session_token = None
        self.permissions = {}
        self.state = "init"         # init, unpaired, pairing, connected, offline, denied
        self.last_error = None
        self.ws_connected = False
        self.ws_last_message = None
        self.realtime = False       # True si le WebSocket a déjà fonctionné
        self._pairing = None        # {"track_id", "app_token", "status"}
        self._login_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task] = []
        # Rappels du registre des appareils (branchés par DeviceService)
        self.on_inventory = None    # f(hosts)            inventaire complet
        self.on_host = None         # f(host, online)     événement temps réel
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ cycle
    async def start(self):
        self._tasks = [asyncio.create_task(self._supervise(), name="freebox-supervisor")]

    async def stop(self):
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.http.aclose()

    def status(self):
        return {
            "state": self.state, "url": self.url,
            "api_version": self.info.get("api_version"), "model": self.info.get("box_model_name"),
            "device_type": self.info.get("device_type"), "paired": bool(security.get_secret(TOKEN_SECRET)),
            "realtime": self.ws_connected, "realtime_ever": self.realtime,
            "last_realtime_message": self.ws_last_message, "permissions": self.permissions,
            "pairing": (self._pairing or {}).get("status"), "error": self.last_error,
        }

    def _set_state(self, state, error=None):
        changed = state != self.state
        self.state, self.last_error = state, error
        if changed:
            events.notify_clients("freebox", {"status": self.status()})

    # -------------------------------------------------------------- découverte
    async def discover(self):
        r = await self.http.get(self.url + "/api_version")
        r.raise_for_status()
        self.info = r.json()
        major = str(self.info.get("api_version", "4.0")).split(".")[0]
        self.base = f"{self.url}{self.info.get('api_base_url', '/api/')}v{major}"
        return self.info

    # ------------------------------------------------------------- association
    async def pair_start(self):
        if not self.base:
            await self.discover()
        res = await self._call("POST", "/login/authorize/", {
            "app_id": APP_ID, "app_name": APP_NAME, "app_version": APP_VERSION,
            "device_name": config.DEVICE_NAME}, auth=False)
        self._pairing = {"track_id": res["track_id"], "app_token": res["app_token"], "status": "pending"}
        self._set_state("pairing")
        asyncio.create_task(self._pair_wait())
        return self._pairing["status"]

    async def _pair_wait(self):
        p = self._pairing
        deadline = time.time() + 180
        while p is self._pairing and time.time() < deadline:
            await asyncio.sleep(2)
            try:
                st = (await self._call("GET", f"/login/authorize/{p['track_id']}", auth=False)).get("status")
            except Exception as e:
                log.warning("Suivi de l'association : %s", e)
                continue
            p["status"] = st
            events.notify_clients("freebox", {"status": self.status()})
            if st == "granted":
                security.set_secret(TOKEN_SECRET, p.pop("app_token"))
                events.publish("freebox.paired", {"model": self.info.get("box_model_name")}, "notice")
                self.session_token = None
                self._set_state("init")
                return
            if st in ("denied", "timeout", "unknown"):
                self._set_state("unpaired", st)
                return
        if p is self._pairing and p["status"] == "pending":
            p["status"] = "timeout"
            self._set_state("unpaired", "timeout")

    def unpair(self):
        security.set_secret(TOKEN_SECRET, None)
        self.session_token = None
        self._pairing = None
        self._set_state("unpaired")

    # ------------------------------------------------------------------ session
    async def login(self):
        async with self._login_lock:
            token = security.get_secret(TOKEN_SECRET)
            if not token:
                self._set_state("unpaired")
                raise FreeboxError("Application non associée à la Freebox", "unpaired")
            if not self.base:
                await self.discover()
            challenge = (await self._call("GET", "/login/", auth=False))["challenge"]
            pwd = hmac.new(token.encode(), challenge.encode(), hashlib.sha1).hexdigest()
            try:
                res = await self._call("POST", "/login/session/", {"app_id": APP_ID, "password": pwd}, auth=False)
            except FreeboxError as e:
                if e.code in ("invalid_token", "pending_token"):
                    self._set_state("denied", e.code)
                raise
            self.session_token = res["session_token"]
            self.permissions = res.get("permissions") or {}
            self._set_state("connected")
            return self.permissions

    async def _call(self, method, path, body=None, auth=True):
        headers = {"X-Fbx-App-Auth": self.session_token} if auth and self.session_token else {}
        try:
            r = await self.http.request(method, self.base + path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise FreeboxError(f"Freebox injoignable : {e}", "unreachable") from e
        try:
            payload = r.json()
        except ValueError:
            raise FreeboxError(f"{method} {path} : HTTP {r.status_code}", "http") from None
        if not payload.get("success"):
            raise FreeboxError(payload.get("msg") or "erreur", payload.get("error_code"))
        return payload.get("result")

    async def request(self, method, path, body=None):
        """Requête authentifiée, avec ouverture ou renouvellement de session au besoin."""
        if not self.session_token:
            await self.login()
        try:
            return await self._call(method, path, body)
        except FreeboxError as e:
            if e.code in ("auth_required", "invalid_session"):
                self.session_token = None
                await self.login()
                return await self._call(method, path, body)
            raise

    async def get(self, path):
        return await self.request("GET", path)

    # ------------------------------------------------------------- supervision
    async def _supervise(self):
        """Garde la connexion vivante : session, WebSocket, repli par interrogation."""
        backoff = 2
        while not self._stop.is_set():
            try:
                if not security.get_secret(TOKEN_SECRET):
                    if self.state not in ("pairing",):
                        await self._safe_discover()
                        self._set_state("unpaired")
                    await asyncio.sleep(5)
                    continue
                if not self.session_token:
                    await self.login()
                await self._poll_hosts()   # état initial (et rattrapage après coupure)
                await self._websocket()     # bloque tant que le WebSocket vit
                backoff = 2
            except asyncio.CancelledError:
                raise
            except FreeboxError as e:
                state = "denied" if e.code in ("invalid_token", "pending_token") else (
                    "unpaired" if e.code == "unpaired" else "offline")
                self._set_state(state, str(e))
            except Exception as e:
                log.warning("Supervision Freebox : %s", e)
                self._set_state("offline", str(e))
            # Coupure : interrogation périodique en attendant de retrouver le temps réel
            await self._fallback_wait(backoff)
            backoff = min(backoff * 2, 120)

    async def _safe_discover(self):
        try:
            await self.discover()
        except Exception as e:
            self.last_error = str(e)

    async def _fallback_wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end and not self._stop.is_set():
            await asyncio.sleep(min(POLL_FALLBACK_S, max(1, end - time.time())))
            if self.session_token and time.time() < end:
                try:
                    await self._poll_hosts()
                except Exception:
                    pass

    async def _websocket(self):
        ws_url = self.base.replace("http://", "ws://").replace("https://", "wss://") + "/ws/event"
        try:
            async with websockets.connect(ws_url, additional_headers={"X-Fbx-App-Auth": self.session_token},
                                          ping_interval=30, ping_timeout=30, open_timeout=10,
                                          max_size=2 ** 20) as ws:
                await ws.send(json.dumps({"action": "register", "events": WS_EVENTS}))
                self.ws_connected = self.realtime = True
                events.notify_clients("freebox", {"status": self.status()})
                if not getattr(self, "_announced_rt", False):
                    events.publish("freebox.realtime_on", {"api_version": self.info.get("api_version")}, "info")
                    self._announced_rt = True
                async for raw in ws:
                    self.ws_last_message = int(time.time())
                    try:
                        await self._on_ws_message(json.loads(raw))
                    except Exception:
                        log.exception("Message WebSocket illisible")
        except websockets.InvalidStatus as e:
            if getattr(e.response, "status_code", 0) in (401, 403):
                self.session_token = None
            raise FreeboxError(f"WebSocket refusé : {e}", "ws") from e
        except (OSError, websockets.ConnectionClosed, asyncio.TimeoutError) as e:
            raise FreeboxError(f"WebSocket interrompu : {e}", "ws") from e
        finally:
            if self.ws_connected:
                self.ws_connected = False
                events.notify_clients("freebox", {"status": self.status()})

    async def _on_ws_message(self, msg):
        if msg.get("action") == "register":
            if not msg.get("success"):
                raise FreeboxError(f"Abonnement refusé : {msg.get('msg')}", "ws")
            return
        if msg.get("action") != "notification" or msg.get("source") != "lan_host":
            return
        host = msg.get("result") or {}
        event = msg.get("event", "")
        online = event.endswith("l3addr_reachable")
        if self.on_host:
            self.on_host(host, online)

    # ------------------------------------------------------------- inventaires
    async def _poll_hosts(self):
        hosts = await self.lan_hosts()
        if self.on_inventory:
            self.on_inventory(hosts)

    async def lan_hosts(self):
        out = []
        for itf in await self.get("/lan/browser/interfaces/") or []:
            for h in await self.get(f"/lan/browser/{itf['name']}/") or []:
                h["_interface"] = itf["name"]
                out.append(h)
        return out

    async def wifi_stations(self):
        out = []
        for ap in await self.get("/wifi/ap/") or []:
            for st in await self.get(f"/wifi/ap/{ap.get('id')}/stations/") or []:
                st["_ap"] = ap.get("name") or ap.get("id")
                st["_band"] = (ap.get("config") or {}).get("band") or ap.get("band")
                out.append(st)
        return out


    # ------------------------------------------------------------- fichiers (disque de la Freebox)
    # Chemins encodés en base64, réutilisés tels que la box les renvoie (normalisation Unicode).
    @staticmethod
    def b64path(path):
        return base64.b64encode(path.encode("utf-8")).decode()

    @staticmethod
    def unb64(p):
        try:
            return base64.b64decode(p).decode("utf-8")
        except Exception:
            return p

    async def ls(self, path="/"):
        """Contenu d'un dossier : [{name, path (lisible), type, size, modification}]."""
        res = await self.get(f"/fs/ls/{self.b64path(path)}?removeHidden=1") or []
        if isinstance(res, dict):                 # certaines versions enveloppent la liste
            res = next((v for v in res.values() if isinstance(v, list)), [res] if res.get("name") else [])
        if not isinstance(res, list):
            log.warning("fs/ls %s : réponse inattendue %r", path, res)
            return []
        out = []
        for f in res:
            if isinstance(f, str):                # simple liste de noms
                f = {"name": f, "type": "dir" if path == "/" else None}
            if not isinstance(f, dict) or f.get("name") in (None, ".", ".."):
                continue
            out.append({"name": f["name"], "path": self.unb64(f.get("path") or "") or (path.rstrip("/") + "/" + f["name"]),
                        "type": f.get("type"), "size": f.get("size") or 0, "modification": f.get("modification")})
        if res and not out:
            log.warning("fs/ls %s : format inconnu %r", path, res[:3])
        return out

    async def mkdir(self, parent, name):
        return await self.request("POST", "/fs/mkdir/", {"parent": self.b64path(parent), "dirname": name})

    async def rm(self, paths):
        return await self.request("POST", "/fs/rm/", {"files": [self.b64path(p) for p in paths]})

    async def download(self, path, limit=300 * 1048576):
        if not self.session_token:
            await self.login()
        for attempt in (1, 2):
            try:
                r = await self.http.get(f"{self.base}/dl/{self.b64path(path)}", headers={"X-Fbx-App-Auth": self.session_token},
                                        timeout=120)
            except httpx.HTTPError as e:
                raise FreeboxError(f"Freebox injoignable : {e}", "unreachable") from e
            if r.status_code in (401, 403) and attempt == 1:
                self.session_token = None
                await self.login()
                continue
            if r.status_code != 200 or "application/json" in r.headers.get("content-type", ""):
                try:
                    msg = r.json().get("msg")
                except ValueError:
                    msg = None
                raise FreeboxError(msg or f"téléchargement refusé (HTTP {r.status_code})", "download")
            if len(r.content) > limit:
                raise FreeboxError("fichier trop gros", "too_big")
            return r.content

    async def upload(self, dirname, filename, data: bytes, chunk=512 * 1024):
        """Envoi d'un fichier par le WebSocket d'upload (API v4+), en écrasant un fichier du même nom."""
        if not self.session_token:
            await self.login()
        url = self.base.replace("http://", "ws://").replace("https://", "wss://") + "/ws/upload"

        async def expect(ws, done):
            while True:
                raw = await asyncio.wait_for(ws.recv(), 60)
                msg = json.loads(raw) if isinstance(raw, str) else {}
                if not msg.get("success", True):
                    raise FreeboxError(msg.get("msg") or msg.get("error_code") or "envoi refusé", msg.get("error_code"))
                if done(msg):
                    return msg

        try:
            async with websockets.connect(url, additional_headers={"X-Fbx-App-Auth": self.session_token},
                                          open_timeout=10, max_size=2 ** 20) as ws:
                await ws.send(json.dumps({"action": "upload_start", "request_id": 1, "size": len(data),
                                          "dirname": self.b64path(dirname), "filename": filename, "force": "overwrite"}))
                await expect(ws, lambda m: m.get("action", "upload_start") == "upload_start")
                for i in range(0, len(data), chunk):
                    await ws.send(data[i:i + chunk])
                await ws.send(json.dumps({"action": "upload_finalize", "request_id": 1}))
                await expect(ws, lambda m: m.get("complete") or m.get("action") == "upload_finalize")
        except websockets.InvalidStatus as e:
            if getattr(e.response, "status_code", 0) in (401, 403):
                self.session_token = None
            raise FreeboxError(f"envoi refusé : {e}", "upload") from e
        except (OSError, websockets.ConnectionClosed, asyncio.TimeoutError) as e:
            raise FreeboxError(f"envoi interrompu : {e}", "upload") from e


def host_mac(h):
    l2 = h.get("l2ident") or {}
    if isinstance(l2, list):
        l2 = l2[0] if l2 else {}
    return (l2.get("id") or h.get("id", "")).lower().replace("ether-", "")
