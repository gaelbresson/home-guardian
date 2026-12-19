"""Registre des appareils : une fiche unique par adresse MAC.

Alimenté par la Freebox (inventaire, événements temps réel, stations Wi-Fi) et par le
sondage actif. Chaque changement notable devient un événement :
  device.new               premier passage d'un appareil jamais vu
  device.reachable         arrivée sur le réseau (critique si l'appareil est bloqué)
  device.unreachable       départ
  device.identity_changed  nom, système, modèle ou services ouverts qui changent
"""

import json
import logging

from .. import db, events
from . import identify

log = logging.getLogger("hg.devices")

ICONS = {"", "computer", "laptop", "phone", "tablet", "tv", "speaker", "printer", "nas", "camera",
         "console", "router", "bulb", "neon", "led", "plug", "switch", "switch2", "iot", "other"}
EDITABLE = ("name", "room", "icon", "hidden", "note")


# ==========================================================================
# Lecture
# ==========================================================================
def _row(r):
    if not r:
        return None
    for k in ("ips", "host", "identity"):
        r[k] = json.loads(r[k] or ("[]" if k == "ips" else "{}"))
    r["station"] = json.loads(r["station"]) if r.get("station") else None
    for k in ("hidden", "active", "wifi_blocked", "isolated"):
        r[k] = bool(r[k])
    return r


def get(mac):
    return _row(db.one("SELECT * FROM devices WHERE mac=?", (mac.lower(),)))


def all_devices():
    return [_row(r) for r in db.q("SELECT * FROM devices")]


def display_name(d):
    return d.get("name") or d.get("auto_name") or d["mac"]


def summary(d):
    """Vue compacte pour les listes."""
    ident = d.get("identity") or {}
    return {
        "mac": d["mac"], "name": display_name(d), "custom_name": bool(d.get("name")),
        "auto_name": d.get("auto_name"), "vendor": d.get("vendor"), "room": d.get("room"),
        "icon": d.get("icon") or "", "hidden": d["hidden"], "trust": d["trust"], "active": d["active"],
        "ips": d["ips"], "wifi": d["station"] is not None, "first_seen": d["first_seen"],
        "last_seen": d["last_seen"], "wifi_blocked": d["wifi_blocked"], "isolated": d["isolated"],
        "type": ident.get("type"), "kind": ident.get("kind"), "risk_count": ident.get("risk_count", 0),
        "random_mac": identify.is_random_mac(d["mac"]), "probed_at": d.get("probed_at"),
    }


def last_probe(mac):
    r = db.one("SELECT data FROM device_observations WHERE mac=? AND kind='probe' ORDER BY ts DESC LIMIT 1",
               (mac,))
    return json.loads(r["data"]) if r else None


def profile(mac):
    """Fiche complète : registre + synthèse d'identité (passive et active)."""
    d = get(mac)
    if not d:
        return None
    reg = {"label": d.get("name"), "status": d["trust"], "note": d.get("note")}
    p = identify.build_profile(d["mac"], d["host"] or None, d["station"], reg, last_probe(d["mac"]), None)
    p.update({
        "name": display_name(d), "custom_name": d.get("name"), "auto_name": d.get("auto_name"),
        "room": d.get("room"), "icon": d.get("icon") or "", "hidden": d["hidden"], "trust": d["trust"],
        "active": d["active"], "first_seen": d["first_seen"], "last_seen": d["last_seen"],
        "wifi_blocked": d["wifi_blocked"], "isolated": d["isolated"], "probed_at": d.get("probed_at"),
        "host_type_declared": d.get("host_type"),
    })
    return p


# ==========================================================================
# Mise à jour depuis la Freebox
# ==========================================================================
def _ips(host):
    out = []
    for c in host.get("l3connectivities") or []:
        a = c.get("addr")
        if a and a not in out and (c.get("active", True) or c.get("reachable", False)):
            out.append(a)
    v4 = [a for a in out if "." in a]
    return v4 + [a for a in out if ":" in a]


def is_bootstrapped():
    return bool(db.get_setting("devices_bootstrapped"))


def upsert_host(host, online: bool | None = None, via="poll", quiet=False):
    """Crée ou met à jour la fiche d'un appareil vu par la box. Renvoie la fiche."""
    from ..freebox.client import host_mac
    mac = host_mac(host)
    if not mac:
        return None
    now = db.now()
    if online is None:
        online = bool(host.get("reachable") or host.get("active"))
    d = get(mac)
    ips = _ips(host) or (d["ips"] if d else [])
    auto = host.get("primary_name") or (d or {}).get("auto_name")
    if not d:
        db.run("INSERT INTO devices(mac, auto_name, vendor, host_type, first_seen, last_seen, active, ips, interface,"
               " host, updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (mac, auto, host.get("vendor_name") or None, host.get("host_type"),
                host.get("first_activity") or now, now if online else host.get("last_activity"),
                int(online), json.dumps(ips), host.get("_interface"), json.dumps(host), now))
        d = get(mac)
        refresh_identity(d, announce=False)
        if not quiet:
            events.publish("device.new", {"name": display_name(d), "vendor": d.get("vendor"),
                                          "ip": next(iter(ips), None), "via": via},
                           "warning", device=mac)
        return get(mac)
    was = d["active"]
    db.run("UPDATE devices SET auto_name=?, vendor=COALESCE(?, vendor), host_type=COALESCE(?, host_type), "
           "active=?, last_seen=?, ips=?, interface=COALESCE(?, interface), host=?, updated=? WHERE mac=?",
           (auto, host.get("vendor_name") or None, host.get("host_type"), int(online),
            now if online else d["last_seen"], json.dumps(ips), host.get("_interface"),
            json.dumps({**d["host"], **host}), now, mac))
    if was != online and not quiet:
        d = get(mac)
        sev = "critical" if online and d["trust"] == "blocked" else "info"
        events.publish("device.reachable" if online else "device.unreachable",
                       {"name": display_name(d), "ip": next(iter(ips), None), "via": via,
                        "trust": d["trust"]}, sev, device=mac)
    return get(mac)


def sync_inventory(hosts):
    """Inventaire complet de la box (au démarrage, après une coupure, en repli)."""
    first = not is_bootstrapped()
    seen = set()
    for h in hosts:
        d = upsert_host(h, via="poll", quiet=first)
        if d:
            seen.add(d["mac"])
    if first:
        db.set_setting("devices_bootstrapped", db.now())
        events.publish("devices.inventory", {"count": len(seen)}, "notice")
    return len(seen)


def sync_stations(stations):
    """Stations Wi-Fi connectées : bande, signal, débit ; les autres perdent leur statut Wi-Fi."""
    now_macs = set()
    for st in stations:
        mac = (st.get("mac") or "").lower()
        if not mac:
            continue
        now_macs.add(mac)
        d = get(mac)
        if not d:
            host = st.get("host") or {"l2ident": {"id": mac}, "primary_name": st.get("hostname"), "active": True}
            d = upsert_host(host, True, via="wifi")
            if not d:
                continue
        db.run("UPDATE devices SET station=?, updated=? WHERE mac=?",
               (json.dumps({k: v for k, v in st.items() if k != "host"}), db.now(), mac))
    if stations is not None:
        for r in db.q("SELECT mac FROM devices WHERE station IS NOT NULL"):
            if r["mac"] not in now_macs:
                db.run("UPDATE devices SET station=NULL WHERE mac=?", (r["mac"],))


# ==========================================================================
# Identité
# ==========================================================================
def refresh_identity(d, announce=True, compare_ports=False):
    """Recalcule la synthèse d'identité ; signale les changements notables."""
    p = profile(d["mac"])
    if not p:
        return None
    new = {
        "type": p.get("type"), "type_label": p.get("type_label"), "os": p.get("os"), "model": p.get("model"),
        "kind": identify.short_kind(p), "open_ports": (p.get("probe") or {}).get("open_ports") or [],
        "risk_count": sum(r["sev"] in ("ÉLEVÉ", "MOYEN") for r in p.get("risks", [])),
        "names": sorted({n["name"] for n in p.get("names", [])}),
    }
    old = d.get("identity") or {}
    db.run("UPDATE devices SET identity=? WHERE mac=?", (json.dumps(new, ensure_ascii=False), d["mac"]))
    if announce and old:
        changes = {}
        for k in ("os", "model"):
            if old.get(k) and new.get(k) and old[k] != new[k]:
                changes[k] = [old[k], new[k]]
        opened = sorted(set(new["open_ports"]) - set(old.get("open_ports") or []))
        if opened and compare_ports:
            changes["opened_ports"] = opened
        if changes:
            events.publish("device.identity_changed", {"name": display_name(d), "changes": changes},
                           "warning" if "opened_ports" in changes else "notice", device=d["mac"])
    return new


def record_probe(mac, result):
    had_probe = bool((get(mac) or {}).get("probed_at"))
    db.run("INSERT INTO device_observations(mac, ts, kind, data) VALUES(?,?,?,?)",
           (mac, result.get("ts") or db.now(), "probe", json.dumps(result, ensure_ascii=False)))
    db.run("DELETE FROM device_observations WHERE mac=? AND kind='probe' AND id NOT IN "
           "(SELECT id FROM device_observations WHERE mac=? AND kind='probe' ORDER BY ts DESC LIMIT 10)",
           (mac, mac))
    db.run("UPDATE devices SET probed_at=? WHERE mac=?", (result.get("ts") or db.now(), mac))
    d = get(mac)
    return refresh_identity(d, compare_ports=had_probe)


# ==========================================================================
# Modifications par l'utilisateur
# ==========================================================================
def update(mac, fields: dict):
    d = get(mac)
    if not d:
        return None
    sets, params = [], []
    for k in EDITABLE:
        if k in fields:
            v = fields[k]
            if k == "hidden":
                v = int(bool(v))
            elif k == "icon":
                v = v if v in ICONS else ""
            elif isinstance(v, str):
                v = v.strip()[:80] or None
            sets.append(f"{k}=?")
            params.append(v)
    if sets:
        db.run(f"UPDATE devices SET {', '.join(sets)}, updated=? WHERE mac=?", (*params, db.now(), mac))
    return get(mac)


def set_trust(mac, trust):
    db.run("UPDATE devices SET trust=?, updated=? WHERE mac=?", (trust, db.now(), mac))
    return get(mac)


def set_flags(mac, **flags):
    for k, v in flags.items():
        if k in ("wifi_blocked", "isolated"):
            db.run(f"UPDATE devices SET {k}=?, updated=? WHERE mac=?", (int(bool(v)), db.now(), mac))
    return get(mac)


def rooms():
    return [r["room"] for r in db.q("SELECT DISTINCT room FROM devices WHERE room IS NOT NULL ORDER BY room")]


def stale_for_probe(max_age=identify.PROBE_MAX_AGE):
    now = db.now()
    out = []
    for d in all_devices():
        ip = identify.first_ipv4(d["ips"])
        if d["active"] and ip and now - (d.get("probed_at") or 0) > max_age:
            out.append((d["mac"], ip))
    return out
