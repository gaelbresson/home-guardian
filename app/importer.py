"""Assistant d'import : reprend les données de home-hub et de freebox-audit.

Les dossiers sont montés en lecture seule, uniquement le temps de l'import
(docker-compose.import.yml, lancé par import.bat) :
  /import/home-hub        dossier data de home-hub
  /import/freebox-audit   volume de données de freebox-audit
Rien n'est jamais écrit dans ces dossiers. L'import peut être relancé : il ne crée pas de
doublon et ne remplace jamais une valeur déjà renseignée dans home-guardian.
"""

import json
import os
import re
from pathlib import Path

from . import auth, db, events, security
from .devices import registry

HOME_HUB = Path(os.environ.get("HG_IMPORT_HOME_HUB", "/import/home-hub"))
FREEBOX_AUDIT = Path(os.environ.get("HG_IMPORT_FREEBOX_AUDIT", "/import/freebox-audit"))
ICON_MAP = {"bulb": "bulb", "neon": "neon", "led": "led", "plug": "plug", "switch": "switch", "switch2": "switch2"}


def _load(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ==========================================================================
# Lecture des sources
# ==========================================================================
def _home_hub():
    cfg = _load(HOME_HUB / "config.json")
    if not isinstance(cfg, dict):
        return None
    inv = _load(HOME_HUB / "inventory.json", {}) or {}
    tuya = _load(HOME_HUB / "devices.json", []) or []
    uid_to_mac = {d.get("uid"): (d.get("mac") or "").lower() for d in inv.get("devices", []) if d.get("mac")}
    names = {}
    for uid, conf in (cfg.get("devices") or {}).items():
        mac = uid_to_mac.get(uid) or (uid.lower() if re.match(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$", uid.lower()) else None)
        if mac:
            names[mac] = conf
    tuya_map = [{"id": d["tuya"]["id"], "mac": (d.get("mac") or "").lower() or None, "ip": d.get("ip"),
                 "version": d["tuya"].get("version")}
                for d in inv.get("devices", []) if (d.get("tuya") or {}).get("id")]
    return {"cfg": cfg, "inventory": inv.get("devices", []), "tuya": tuya, "names": names, "tuya_map": tuya_map,
            "checkup": _load(HOME_HUB / "checkup_last.json")}


HH_WIDGETS = {"w:summary": "w:devices", "w:network": "w:freebox", "w:cloud": "w:cloud"}


def _map_tiles(layout):
    out = []
    for t in layout:
        tid, size = str((t or {}).get("id", "")), str((t or {}).get("size", "s")).upper()
        size = size if size in ("S", "M", "L") else "S"
        if tid in HH_WIDGETS:
            out.append({"id": HH_WIDGETS[tid], "size": size})
        elif tid.startswith("d:") and re.fullmatch(r"[A-Za-z0-9_-]{6,40}", tid[2:]):
            out.append({"id": "t:" + tid[2:], "size": size})
    return out


def _freebox_audit():
    reg = _load(FREEBOX_AUDIT / "devices.json")
    probes = _load(FREEBOX_AUDIT / "probes.json", {}) or {}
    if reg is None and not probes:
        return None
    return {"registry": reg or {}, "probes": probes}


def preview():
    hh, fa = _home_hub(), _freebox_audit()
    out = {"home_hub": None, "freebox_audit": None, "done": db.get_setting("import_done")}
    if hh:
        users = hh["cfg"].get("users") or {}
        out["home_hub"] = {
            "accounts": sorted(users),
            "accounts_existing": sorted(u for u in users if auth.user_by_name(u)),
            "devices_named": len(hh["names"]),
            "inventory": len(hh["inventory"]),
            "tuya_keys": len(hh["tuya"]),
            "links": len(hh["cfg"].get("links") or []),
            "home_assistant": bool(hh["cfg"].get("ha_url") and hh["cfg"].get("ha_token")),
            "checkup": bool(hh["checkup"]),
        }
    if fa:
        reg = fa["registry"]
        out["freebox_audit"] = {
            "known": sum(1 for v in reg.values() if isinstance(v, dict) and v.get("status") == "known"),
            "blocked": sum(1 for v in reg.values() if isinstance(v, dict) and v.get("status") == "blocked"),
            "labels": sum(1 for v in reg.values() if isinstance(v, dict) and v.get("label")),
            "probes": len(fa["probes"]),
        }
    return out


# ==========================================================================
# Import
# ==========================================================================
def _ensure_device(mac, auto_name=None, vendor=None, first_seen=None, ip=None):
    d = registry.get(mac)
    if d:
        return d
    host = {"l2ident": {"id": mac}, "primary_name": auto_name, "vendor_name": vendor,
            "reachable": False, "active": False, "first_activity": first_seen,
            "l3connectivities": [{"addr": ip, "af": "ipv4", "active": False}] if ip else []}
    return registry.upsert_host(host, False, via="import", quiet=True)


def run(actor: str, include_home_hub=True, include_freebox_audit=True):
    report = {"home_hub": {}, "freebox_audit": {}}
    hh = _home_hub() if include_home_hub else None
    fa = _freebox_audit() if include_freebox_audit else None

    if hh:
        r = report["home_hub"]
        cfg = hh["cfg"]
        # Comptes : rôle administrateur (tous les comptes home-hub avaient tous les droits),
        # second facteur à configurer à la première connexion.
        created = []
        for name, u in (cfg.get("users") or {}).items():
            if auth.user_by_name(name) or not u.get("password_hash") or not auth.valid_username(name):
                continue
            prefs = {k: v for k, v in (u.get("prefs") or {}).items() if k in ("theme", "accent", "density")}
            db.run("INSERT INTO users(username, pw_hash, role, lang, prefs, created) VALUES(?,?,?,?,?,?)",
                   (name, u["password_hash"], "admin", "fr", json.dumps(prefs), u.get("created") or db.now()))
            created.append(name)
        r["accounts"] = created
        # Appareils : noms, pièces, icônes (sans écraser ce qui est déjà renseigné)
        inv = {(d.get("mac") or "").lower(): d for d in hh["inventory"] if d.get("mac")}
        named = 0
        for mac, conf in hh["names"].items():
            src = inv.get(mac, {})
            d = _ensure_device(mac, src.get("hostname"), src.get("vendor"), src.get("first_seen"), src.get("ip"))
            if not d:
                continue
            fields = {}
            if conf.get("name") and not d.get("name"):
                fields["name"] = conf["name"]
            if conf.get("room") and not d.get("room"):
                fields["room"] = conf["room"]
            if conf.get("icon") in ICON_MAP and not d.get("icon"):
                fields["icon"] = ICON_MAP[conf["icon"]]
            if conf.get("hidden") and not d["hidden"]:
                fields["hidden"] = True
            if fields:
                registry.update(mac, fields)
                named += 1
        for mac, src in inv.items():
            _ensure_device(mac, src.get("hostname"), src.get("vendor"), src.get("first_seen"), src.get("ip"))
        r["devices"] = named
        # Tuya : clés locales chiffrées, réglages de pilotage repris au lot 3
        if hh["tuya"] and not security.get_secret("tuya_devices"):
            security.set_secret("tuya_devices", json.dumps(hh["tuya"], ensure_ascii=False))
            r["tuya_keys"] = len(hh["tuya"])
        tuya_conf = {uid: {k: v for k, v in c.items() if k not in ("name", "room", "icon")}
                     for uid, c in (cfg.get("devices") or {}).items()}
        db.set_setting("import.home_hub.tuya", {"links": cfg.get("links") or [], "devices": tuya_conf,
                                                "names": {uid: c.get("name") for uid, c in (cfg.get("devices") or {}).items()},
                                                "map": hh["tuya_map"]})
        r["links"] = len(cfg.get("links") or [])
        # Pilotage Tuya (lot 3) : clés, association, auto-off et liaisons appliqués tout de suite
        from .home import tuya_store
        if hh["tuya"]:
            tuya_store.load_keys(hh["tuya"])
        tuya_store.apply_home_hub_import(force=True)
        # Tableaux de bord : la disposition home-hub de chaque compte, si le compte n'en a pas encore
        tiles_done = []
        for name, u in (cfg.get("users") or {}).items():
            layout = (u.get("prefs") or {}).get("home")
            hg = auth.user_by_name(name)
            if not hg or not isinstance(layout, list):
                continue
            prefs = json.loads(hg["prefs"] or "{}")
            if prefs.get("tiles") is not None:
                continue
            prefs["tiles"] = _map_tiles(layout)
            db.run("UPDATE users SET prefs=? WHERE id=?", (json.dumps(prefs), hg["id"]))
            tiles_done.append(hg["username"])
        r["tiles"] = tiles_done
        # Home Assistant
        if cfg.get("ha_url") and cfg.get("ha_token") and not security.get_secret("ha_token"):
            db.set_setting("ha_url", cfg["ha_url"])
            security.set_secret("ha_token", cfg["ha_token"])
            r["home_assistant"] = True
        if hh["checkup"]:
            db.set_setting("import.home_hub.checkup_last", hh["checkup"])
            r["checkup"] = True

    if fa:
        r = report["freebox_audit"]
        trust = labels = 0
        for mac, v in fa["registry"].items():
            if not isinstance(v, dict):
                continue
            mac = mac.lower()
            d = _ensure_device(mac)
            if not d:
                continue
            if v.get("status") in ("known", "blocked") and d["trust"] == "unknown":
                registry.set_trust(mac, v["status"])
                trust += 1
            if v.get("freebox_blocked"):
                registry.set_flags(mac, wifi_blocked=True)
            fields = {}
            if v.get("label") and not d.get("name"):
                fields["name"] = v["label"]
            if v.get("note") and not d.get("note"):
                fields["note"] = v["note"]
            if fields:
                registry.update(mac, fields)
                labels += 1
        probes = 0
        for mac, pr in fa["probes"].items():
            mac = mac.lower()
            if isinstance(pr, dict) and registry.get(mac) and not registry.last_probe(mac):
                registry.record_probe(mac, pr)
                probes += 1
        r.update({"trust": trust, "labels": labels, "probes": probes})

    db.set_setting("import_done", {"ts": db.now(), "by": actor, "report": report})
    events.audit(actor, "ui", "import.run", None, report)
    events.publish("import.done", {"home_hub": bool(hh), "freebox_audit": bool(fa),
                                   "accounts": len(report["home_hub"].get("accounts", [])),
                                   "devices": report["home_hub"].get("devices", 0) + report["freebox_audit"].get("labels", 0)},
                   "notice")
    return report
