"""Connecteurs : reconnaître les objets qui émettent des mesures et entretenir la liaison avec eux.

Un connecteur sait :
  - reconnaître un objet de sa famille à partir de ce que home-guardian sait déjà de lui
    (ports ouverts, services mDNS relevés par le sondage de l'inventaire) ;
  - s'y connecter, décrire ses entités et s'abonner à leurs changements.

La reconnaissance est automatique. La connexion ne l'est que si l'objet ne demande rien :
un objet protégé par une clé (ESPHome chiffré) attend qu'un administrateur la saisisse.
Rien n'est jamais tenté pour contourner une protection.
"""

import asyncio
import json
import logging

from .. import db, events, security
from ..devices import registry
from . import DISCOVERY_SETTING, get_device, devices as tracked
from . import esphome

log = logging.getLogger("hg.sensors")
CONNECTORS = {"esphome": esphome}
DISCOVERY_EVERY = 10 * 60


def secret_name(mac):
    return f"sensor_key:{mac.lower()}"


def device_ip(d):
    """Adresse IPv4 actuelle d'un appareil de l'inventaire."""
    for ip in (d or {}).get("ips") or []:
        if isinstance(ip, str) and ip.count(".") == 3:
            return ip
    return None


def detect(d):
    """Famille de capteurs reconnue pour un appareil de l'inventaire, ou None."""
    ident = d.get("identity") or {}
    probe = registry.last_probe(d["mac"]) or {}
    mdns = {s.get("type") for s in probe.get("mdns") or []}
    for kind, mod in CONNECTORS.items():
        if mod.matches(set(ident.get("open_ports") or []) | set(probe.get("open_ports") or []), mdns):
            return kind
    return None


def candidates():
    """Objets de l'inventaire capables d'émettre des mesures et pas encore suivis."""
    done = {d["mac"] for d in tracked()}
    out = []
    for d in registry.all_devices():
        if d["mac"] in done or d["trust"] == "blocked":
            continue
        kind = detect(d)
        if not kind:
            continue
        mod = CONNECTORS[kind]
        out.append({"mac": d["mac"], "name": registry.display_name(d), "kind": kind, "label": mod.LABEL,
                    "ip": device_ip(d), "active": bool(d["active"]), "trust": d["trust"],
                    "port": mod.DEFAULT_PORT, "key_hint": mod.KEY_HINT})
    return sorted(out, key=lambda c: (not c["active"], c["name"].lower()))


class SensorHub:
    """Une tâche par objet suivi : connexion, abonnement, reconnexion."""

    def __init__(self):
        self.tasks: dict[str, asyncio.Task] = {}
        self.loop_task = None

    async def start(self):
        for d in tracked():
            if d["enabled"]:
                self.follow(d["mac"])
        self.loop_task = asyncio.create_task(self._discovery(), name="sensors-discovery")

    async def stop(self):
        tasks = list(self.tasks.values()) + ([self.loop_task] if self.loop_task else [])
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        from . import flush
        flush()

    def follow(self, mac):
        self.unfollow(mac)
        d = get_device(mac)
        if d and d["enabled"]:
            mod = CONNECTORS[d["kind"]]
            self.tasks[mac] = asyncio.create_task(mod.run(mac, self.address, lambda: security.get_secret(secret_name(mac))),
                                                  name=f"sensor-{mac}")

    def unfollow(self, mac):
        t = self.tasks.pop(mac, None)
        if t:
            t.cancel()

    @staticmethod
    def address(mac):
        """Adresse à jour (la Freebox peut en attribuer une autre), sinon la dernière connue."""
        ip = device_ip(registry.get(mac))
        d = get_device(mac)
        return ip or (d or {}).get("host"), (d or {}).get("port")

    async def _discovery(self):
        await asyncio.sleep(60)
        while True:
            try:
                announce_new()
            except Exception:
                log.exception("Découverte des capteurs")
            await asyncio.sleep(DISCOVERY_EVERY)


def announce_new():
    """Annonce une fois chaque objet capable d'émettre des mesures qui n'est pas encore suivi."""
    done = set(db.get_setting(DISCOVERY_SETTING) or [])
    new = [c for c in candidates() if c["mac"] not in done and c["active"]]
    for c in new:
        events.publish("sensor.discovered", {"name": c["name"], "label": c["label"], "kind": c["kind"]},
                       "notice", device=c["mac"])
        done.add(c["mac"])
    if new:
        db.set_setting(DISCOVERY_SETTING, sorted(done))
    return new
