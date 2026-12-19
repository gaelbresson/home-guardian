"""Tâches de fond des appareils : synchronisation Freebox, stations Wi-Fi, sondage actif."""

import asyncio
import logging

from .. import db, events
from . import identify, registry

log = logging.getLogger("hg.devices")
WIFI_EVERY_S = 300
STALE_SCAN_S = 1800


class DeviceService:
    def __init__(self, fb):
        self.fb = fb
        self.queue: asyncio.Queue = asyncio.Queue()
        self.queued: set[str] = set()
        self.probing: str | None = None
        self.tasks: list[asyncio.Task] = []
        fb.on_inventory = self._on_inventory
        fb.on_host = self._on_host

    # ------------------------------------------------------------- rappels box
    def _on_inventory(self, hosts):
        registry.sync_inventory(hosts)
        if registry.is_bootstrapped():
            for mac, ip in registry.stale_for_probe():
                self.enqueue(mac)

    def _on_host(self, host, online):
        d = registry.upsert_host(host, online, via="realtime")
        if d and online and identify.first_ipv4(d["ips"]) and \
                db.now() - (d.get("probed_at") or 0) > identify.PROBE_MAX_AGE:
            self.enqueue(d["mac"])

    # ------------------------------------------------------------- cycle
    async def start(self):
        events.subscribe("device.new", self._on_new)
        self.tasks = [asyncio.create_task(self._wifi_loop(), name="devices-wifi"),
                      asyncio.create_task(self._probe_worker(), name="devices-probe"),
                      asyncio.create_task(self._stale_loop(), name="devices-stale")]

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _on_new(self, event):
        if event.get("device"):
            self.enqueue(event["device"], first=True)

    def enqueue(self, mac, first=False):
        if mac in self.queued or not db.get_setting("probe_enabled", True):
            return False
        self.queued.add(mac)
        self.queue.put_nowait(mac)
        return True

    # ------------------------------------------------------------- Wi-Fi
    async def refresh_wifi(self):
        stations = await self.fb.wifi_stations()
        registry.sync_stations(stations)
        from ..network import traffic
        traffic.record(stations, every=WIFI_EVERY_S)
        return len(stations)

    async def _wifi_loop(self):
        await asyncio.sleep(10)
        while True:
            done = False
            if self.fb.state == "connected":
                try:
                    await self.refresh_wifi()
                    done = True
                except Exception as e:
                    log.info("Stations Wi-Fi indisponibles : %s", e)
            # Freebox pas encore prête (démarrage, association) : on réessaie vite plutôt que dans 5 minutes
            await asyncio.sleep(WIFI_EVERY_S if done else 15)

    # ------------------------------------------------------------- sondage actif
    async def probe_now(self, mac):
        d = registry.get(mac)
        ip = identify.first_ipv4(d["ips"]) if d else None
        if not ip:
            return None
        self.probing = mac
        try:
            result = await asyncio.to_thread(identify.probe, ip)
        finally:
            self.probing = None
        registry.record_probe(mac, result)
        return result

    async def _probe_worker(self):
        while True:
            mac = await self.queue.get()
            self.queued.discard(mac)
            try:
                d = registry.get(mac)
                if d and d["active"] and db.get_setting("probe_enabled", True):
                    await self.probe_now(mac)
            except Exception:
                log.exception("Sondage de %s en échec", mac)
            await asyncio.sleep(1)

    async def _stale_loop(self):
        while True:
            await asyncio.sleep(STALE_SCAN_S)
            if registry.is_bootstrapped():
                for mac, _ in registry.stale_for_probe():
                    self.enqueue(mac)

    def status(self):
        return {"probing": self.probing, "queued": len(self.queued),
                "probe_enabled": bool(db.get_setting("probe_enabled", True))}
