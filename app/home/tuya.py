"""Pilotage local des objets Tuya (repris de home-hub, éprouvé sur les appareils de la maison).

- Commandes et lecture d'état en local (tinytuya), sans passer par le cloud.
- Santé : chaque objet est interrogé toutes les minutes ; passage hors ligne / en ligne = événement.
- Auto-off et interrupteurs liés : une connexion locale permanente par objet concerné (la plupart
  des objets Tuya n'acceptent qu'une connexion locale, les deux fonctions la partagent). L'objet
  pousse chaque changement d'état, bouton mural compris.
    · Auto-off : à l'allumage, home-guardian lance la minuterie de l'objet lui-même.
    · Liaisons : quand un interrupteur lié change, les autres prennent le même état. Les boucles
      sont évitées deux fois : un état déjà connu n'est jamais repropagé, et ce que l'objet renvoie
      dans les secondes qui suivent notre propre commande est pris pour un écho.
- Association : identifiant Tuya -> adresse MAC (suffixe de l'identifiant, import home-hub ou
  essai des clés sur les appareils dont le port 6668 est ouvert), l'IP suivant la fiche appareil.
"""

import asyncio
import concurrent.futures as cf
import logging
import re
import socket
import threading
import time
from collections import deque

from .. import db, events
from ..devices import registry
from . import tuya_store as store

log = logging.getLogger("hg.tuya")

try:
    import tinytuya
except ImportError:      # pragma: no cover
    tinytuya = None

VERSIONS = ("3.3", "3.4", "3.5")
HEALTH_EVERY_S = 60
SWITCH_HEALTH_EVERY_S = 300        # interrupteurs muraux : contrôle espacé (chaque connexion sollicite leur petite puce)
SWITCH_CATS = {"kg", "tdq", "kgq"}


def check_every(d):
    return SWITCH_HEALTH_EVERY_S if (d.get("category") or "").lower() in SWITCH_CATS else HEALTH_EVERY_S
BIND_EVERY_S = 600
LINK_ECHO = 3
LINK_STALE = 60
CLOUD_PROFILE = "Tuya local"     # même profil Freebox que home-hub
PORTS: dict[str, int] = {}       # tests : port local d'un objet simulé (6668 sinon)


def _device(d, retries=3, timeout=5, version=None):
    dev = tinytuya.Device(d["id"], d["ip"], store.key(d), version=float(version or d.get("version") or 3.3),
                          port=PORTS.get(d["id"], 6668))
    dev.set_socketTimeout(timeout)
    dev.set_socketRetryLimit(retries)
    return dev


def _port_open(ip, port=6668, timeout=1.5):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


class TuyaManager:
    def __init__(self, fb=None):
        self.fb = fb
        self.watch_state: dict[str, dict] = {}
        self.link_known: dict = {}
        self.link_mute: dict = {}
        self.link_lock = threading.Lock()
        self.tasks: list[asyncio.Task] = []
        self.pool = cf.ThreadPoolExecutor(16, thread_name_prefix="tuya")
        self.binding = False
        self.last_check: dict[str, float] = {}

    # ------------------------------------------------------------------ cycle
    async def start(self):
        store.apply_home_hub_import()
        self.tasks = [asyncio.create_task(self._health_loop(), name="tuya-health"),
                      asyncio.create_task(self._bind_loop(), name="tuya-bind")]
        self.watch_sync()

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        for uid in list(self.watch_state):
            self.watch_state.pop(uid)["thread"] = None
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.pool.shutdown(wait=False, cancel_futures=True)

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.pool, fn, *args)

    # ------------------------------------------------------------------ état / commandes
    def _status_sync(self, tid, retries=3):
        d = store.get(tid)
        if not d or not d["ip"] or not store.key(d):
            return {"Error": "not_bound"}
        versions = [d["version"]] if d["version"] else list(VERSIONS)
        last = None
        for v in versions:
            st = _device(d, retries=retries, version=v).status()
            if st and "dps" in st:
                if not d["version"]:
                    store.bind(tid, version=v)
                return st
            last = st
        return last or {"Error": "no response"}

    async def status(self, tid):
        w = self.watch_state.get(tid)
        if w and w.get("status") == "watching":     # connexion permanente : état déjà poussé par l'objet
            return {"dps": store.get(tid)["dps"], "watching": True}
        st = await self._run(self._status_sync, tid)
        if st and "dps" in st:
            store.merge_dps(tid, st["dps"])
        return st

    def _set_sync(self, tid, dp, value):
        d = store.get(tid)
        if not d or not d["ip"]:
            return {"Error": "not_bound"}
        return _device(d).set_value(str(dp), value)

    async def set(self, tid, dp, value, actor="system"):
        """Commande un point de données ; passe par la connexion permanente si elle existe."""
        dp = str(dp)
        before = ((store.get(tid) or {}).get("dps") or {}).get(dp)
        w = self.watch_state.get(tid)
        if w and w.get("status") == "watching":
            w["queue"].append((dp, value, time.time()))     # envoyé par la connexion permanente
            store.merge_dps(tid, {dp: value})
            if isinstance(value, bool):
                self._propagate(tid, dp, value)
            r = {"queued": True}
        else:
            r = await self._run(self._set_sync, tid, dp, value)
            if r and "Error" in r:
                return r
            store.merge_dps(tid, {dp: value})
            if isinstance(value, bool):
                self._propagate(tid, dp, value)     # une liaison suit aussi les commandes de l'interface
        if before != value:                  # pas d'annonce si l'état ne change pas
            self._announce_switch(tid, dp, value, actor)
        return r or {"ok": True}

    def _announce_switch(self, tid, dp, value, actor):
        d = store.get(tid)
        if d and isinstance(value, bool) and dp in store.switch_points(d):
            events.publish("home.switch", {"name": store.display_name(d), "dp": dp, "on": value,
                                           "by": actor, "channels": len(store.switch_points(d))},
                           "info", device=d.get("mac"))

    # ------------------------------------------------------------------ santé
    def _health_one(self, d):
        if d["id"] in self.watch_state and self.watch_state[d["id"]].get("status") == "watching":
            return d["id"], True, None, None, None      # surveillé en continu par sa connexion permanente
        t0 = time.perf_counter()
        st = self._status_sync(d["id"], retries=1)
        ms = (time.perf_counter() - t0) * 1000
        if st and "dps" in st:
            return d["id"], True, None, st["dps"], ms
        return d["id"], False, (st or {}).get("Error", "no response"), None, ms

    def health_round(self, now=None):
        now = now or time.time()
        devs = [d for d in store.all_devices() if d["ip"] and d["key_enc"]
                and now - self.last_check.get(d["id"], 0) >= check_every(d) - 5]
        for d in devs:
            self.last_check[d["id"]] = now
        every = {d["id"]: check_every(d) for d in devs}
        for tid, ok, err, dps, ms in self.pool.map(self._health_one, devs):
            if ms is not None:
                store.record_latency(tid, ms if ok else None, ok)
            was, now = store.record_health(tid, ok, err, dps, grace=max(180, 2 * every[tid] + 30))
            if was is not None and was != now:
                d = store.get(tid)
                events.publish("home.online" if now else "home.offline",
                               {"name": store.display_name(d), "error": err}, "info" if now else "warning",
                               device=d.get("mac"))

    async def _health_loop(self):
        await asyncio.sleep(5)
        while True:
            try:
                store.refresh_ips()
                if tinytuya:
                    await asyncio.to_thread(self.health_round)
            except Exception:
                log.exception("Santé Tuya")
            await asyncio.sleep(HEALTH_EVERY_S)

    # ------------------------------------------------------------------ association
    def discover(self, announce=False):
        """Associe les objets Tuya à leur appareil (MAC) et trouve leur version de protocole."""
        if self.binding or not tinytuya:
            return 0
        self.binding = True
        n = 0
        try:
            store.refresh_ips()
            reg = {d["mac"]: d for d in registry.all_devices()}
            # 1. l'identifiant de beaucoup d'objets (modules ESP) se termine par leur adresse MAC
            for d in store.all_devices():
                if d["mac"]:
                    continue
                suffix = d["id"][-12:].lower()
                if re.fullmatch(r"[0-9a-f]{12}", suffix):
                    mac = ":".join(suffix[i:i + 2] for i in range(0, 12, 2))
                    if mac in reg:
                        ip = next((a for a in reg[mac]["ips"] if "." in a), None)
                        store.bind(d["id"], mac, ip)
                        n += 1
            # 2. les autres : essai des clés restantes sur les appareils dont le port Tuya est ouvert
            unbound = [d for d in store.all_devices() if not d["mac"] and d["key_enc"]]
            if unbound:
                taken = {d["mac"] for d in store.all_devices() if d["mac"]}
                cands = [r for r in reg.values() if r["active"] and r["mac"] not in taken
                         and any("." in a for a in r["ips"])]
                ips = {next(a for a in r["ips"] if "." in a): r["mac"] for r in cands}
                open_ips = [ip for ip, ok in zip(ips, self.pool.map(_port_open, ips)) if ok]
                for ip in open_ips:
                    for d in [u for u in unbound if not store.get(u["id"])["mac"]]:
                        found = False
                        for v in VERSIONS:
                            dev = tinytuya.Device(d["id"], ip, store.key(d), version=float(v))
                            dev.set_socketTimeout(2.5)
                            dev.set_socketRetryLimit(1)
                            st = dev.status()
                            if st and "dps" in st:
                                store.bind(d["id"], ips[ip], ip, v)
                                store.merge_dps(d["id"], st["dps"])
                                n += 1
                                found = True
                                break
                        if found:
                            break
            # 3. version de protocole inconnue
            for d in store.all_devices():
                if d["ip"] and not d["version"] and d["key_enc"]:
                    self._status_sync(d["id"], retries=1)
        except Exception as e:                      # une recherche ratée ne doit pas rester silencieuse
            log.warning("Recherche des objets Tuya : %s", e)
        finally:
            self.binding = False
        if n:
            self.watch_sync()
        if announce:
            left = sum(1 for d in store.all_devices() if d["key_enc"] and not d["ip"])
            events.publish("home.discovered", {"bound": n, "left": left}, "notice" if n else "info")
        return n

    async def _bind_loop(self):
        await asyncio.sleep(30)
        while True:
            try:
                if any(not d["mac"] or not d["version"] for d in store.all_devices()):
                    await asyncio.to_thread(self.discover)
            except Exception:
                log.exception("Association Tuya")
            await asyncio.sleep(BIND_EVERY_S)

    # ------------------------------------------------------------------ liaisons et auto-off
    def _mute(self, tid, dp, value):
        """Ce que l'objet renverra dans les secondes qui suivent notre commande est un écho."""
        self.link_mute[(tid, dp)] = (time.time() + LINK_ECHO, value)

    def _is_echo(self, tid, dp, value):
        until, expected = self.link_mute.get((tid, dp), (0, None))
        return time.time() < until and value == expected

    def _propagate(self, tid, dp, value):
        """Un interrupteur a changé : les interrupteurs liés prennent le même état."""
        now = time.time()
        with self.link_lock:
            self.link_known[(tid, dp)] = value
            peers = store.link_peers(tid, dp)
        for peer in peers:
            with self.link_lock:
                if self.link_known.get(peer) == value:
                    continue
                self.link_known[peer] = value
                self._mute(peer[0], peer[1], value)
            st = self.watch_state.get(peer[0])
            if st:
                st["queue"].append((peer[1], value, now))
            else:
                self.pool.submit(self._set_sync, peer[0], peer[1], value)

    def link_seen(self, tid, dp, value):
        with self.link_lock:
            prev = self.link_known.get((tid, dp))
            self.link_known[(tid, dp)] = value
            if prev is None or prev == value or self._is_echo(tid, dp, value):
                return      # premier état (démarrage), pas de changement, ou écho de notre commande
        self._propagate(tid, dp, value)

    def watch_sync(self):
        """Une connexion permanente pour chaque objet avec auto-off ou liaison ; arrêt des autres."""
        if not tinytuya:
            return
        wanted = {t for t in store.watched_ids() if (store.get(t) or {}).get("ip")}
        for tid in list(self.watch_state):
            if tid not in wanted:
                self.watch_state.pop(tid)["thread"] = None     # le fil le voit et s'arrête
        for tid in wanted:
            cur = self.watch_state.get(tid)
            if not (cur and cur.get("thread") and cur["thread"].is_alive()):
                st = {"status": "starting", "last": None, "queue": deque()}
                self.watch_state[tid] = st
                t = threading.Thread(target=self._watch, args=(tid,), daemon=True, name="watch " + tid)
                st["thread"] = t
                t.start()

    def _watch(self, tid):
        me = threading.current_thread()
        st = self.watch_state[tid]
        while st.get("thread") is me and tid in store.watched_ids():
            dev = None
            try:
                d = store.get(tid)
                dev = _device(d)
                pairs = store.auto_off_pairs(d)
                dev.set_socketPersistent(True)
                dev.set_socketTimeout(5)
                dev.set_socketRetryLimit(1)

                def handle(dps, at_connect=False):
                    if not dps:
                        return
                    old = store.get(tid)["dps"]
                    store.merge_dps(tid, dps)
                    for sw, secs in store.get(tid)["auto_off"].items():
                        cd = pairs.get(sw)
                        # interrupteur qui vient de s'allumer (ou allumé à la (re)connexion sans minuterie en cours)
                        if cd and dps.get(sw) is True and not (at_connect and dps.get(cd)):
                            dev.set_value(cd, secs, nowait=True)
                            st["last"] = {"time": time.time(), "switch": sw, "secs": secs}
                    for sw in store.linked_dps(tid):
                        if isinstance(dps.get(sw), bool):
                            self.link_seen(tid, sw, dps[sw])
                    if not at_connect:
                        for sw in store.switch_points(store.get(tid)):
                            if isinstance(dps.get(sw), bool) and old.get(sw) != dps[sw] \
                                    and not self._is_echo(tid, sw, dps[sw]):
                                self._announce_switch(tid, sw, dps[sw], "device")

                def send_queued():
                    """Envoie les états demandés (seulement le dernier par interrupteur)."""
                    latest = {}
                    while st["queue"]:
                        dp, value, at = st["queue"].popleft()
                        latest[dp] = (value, at)
                    sent = {}
                    for dp, (value, at) in latest.items():
                        if time.time() - at > LINK_STALE:
                            with self.link_lock:
                                self.link_known.pop((tid, dp), None)
                            continue
                        with self.link_lock:
                            self._mute(tid, dp, value)
                        dev.set_value(dp, value, nowait=True)
                        sent[dp] = value
                    return sent

                t0 = time.perf_counter()
                first = dev.status() or {}
                store.record_latency(tid, (time.perf_counter() - t0) * 1000 if "dps" in first else None, "dps" in first, "connect")
                if "dps" not in first:
                    raise ConnectionError(first.get("Error") or "no answer")
                st["status"] = "watching"
                store.record_health(tid, True, None, first["dps"])
                handle(dict(first["dps"], **send_queued()), at_connect=True)
                dev.set_socketTimeout(1)
                last_beat, errors = time.time(), 0
                while st.get("thread") is me and tid in store.watched_ids():
                    if st["queue"]:
                        handle(send_queued())
                    msg = dev.receive()
                    if isinstance(msg, dict) and msg.get("dps"):
                        handle(msg["dps"])
                        errors = 0
                    elif isinstance(msg, dict) and msg.get("Error") and "timeout" not in str(msg.get("Error")).lower():
                        errors += 1
                        if errors >= 3:
                            raise ConnectionError(msg.get("Error"))
                    if time.time() - last_beat > 9:
                        dev.heartbeat(nowait=True)
                        last_beat = time.time()
            except Exception as e:
                st["status"] = f"reconnecting ({e})"
                try:
                    dev and dev.close()
                except Exception:
                    pass
                time.sleep(5)
        if self.watch_state.get(tid) is st:
            self.watch_state.pop(tid, None)

    def watch_status(self, tid):
        w = self.watch_state.get(tid)
        return {"status": w["status"], "last": w["last"]} if w else None

    # ------------------------------------------------------------------ coupure du cloud
    async def _cloud_profile(self, fb, create=True):
        for p in await fb.get("/profile/") or []:
            if p.get("name") == CLOUD_PROFILE:
                return p["id"]
        if not create:
            return None
        return (await fb.request("POST", "/profile/", {
            "name": CLOUD_PROFILE, "icon": "/resources/images/profile/profile_01.png"}))["id"]

    async def cloud_state(self, fb):
        macs = sorted({d["mac"] for d in store.all_devices() if d["mac"]})
        pid = await self._cloud_profile(fb, create=False)
        if pid is None:
            return {"blocked": False, "covered": 0, "total": len(macs)}
        nc = await fb.get(f"/network_control/{pid}") or {}
        inside = {m.lower() for m in nc.get("macs") or []}
        return {"blocked": nc.get("current_mode") == "denied" or (nc.get("override") and nc.get("override_mode") == "denied"),
                "covered": len(inside & set(macs)), "total": len(macs)}

    async def set_cloud(self, fb, blocked: bool):
        pid = await self._cloud_profile(fb)
        nc = await fb.get(f"/network_control/{pid}") or {}
        macs = sorted({m.lower() for m in nc.get("macs") or []} | {d["mac"] for d in store.all_devices() if d["mac"]})
        await fb.request("PUT", f"/network_control/{pid}", {
            "profile_id": pid, "macs": macs, "override": blocked, "override_mode": "denied", "override_until": 0})
        return await self.cloud_state(fb)
