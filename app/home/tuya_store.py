"""Objets Tuya : stockage (clés chiffrées), points de données, liaisons, association aux appareils."""

import json
import re

from .. import db, security
from ..devices import registry

SWITCH_CODE = re.compile(r"switch(_led)?(_\d+)?")
AUTO_OFF_CODE = re.compile(r"switch(_\d+)?")


def _row(r):
    if not r:
        return None
    for k in ("mapping", "dps", "auto_off"):
        r[k] = json.loads(r[k] or "{}")
    r["online"] = bool(r["online"])
    return r


def get(tid):
    return _row(db.one("SELECT * FROM tuya_devices WHERE id=?", (tid,)))


def all_devices():
    return [_row(r) for r in db.q("SELECT * FROM tuya_devices ORDER BY name")]


def by_mac(mac):
    return _row(db.one("SELECT * FROM tuya_devices WHERE mac=?", (mac.lower(),)))


def key(d):
    return security.decrypt(d["key_enc"]) if d and d.get("key_enc") else None


def has_keys():
    return db.one("SELECT COUNT(*) AS n FROM tuya_devices WHERE key_enc IS NOT NULL")["n"] > 0


# ==========================================================================
# Chargement des clés (devices.json au format tinytuya)
# ==========================================================================
def load_keys(devices: list, source="import"):
    """Ajoute ou met à jour les objets ; ne touche ni à l'association ni aux réglages existants."""
    n = 0
    for d in devices or []:
        tid = d.get("id")
        if not tid or not d.get("key"):
            continue
        cur = get(tid)
        if cur:
            db.run("UPDATE tuya_devices SET name=?, key_enc=?, category=?, product_name=?, model=?, mapping=?, updated=? "
                   "WHERE id=?", (d.get("name"), security.encrypt(d["key"]), d.get("category"), d.get("product_name"),
                                  d.get("model"), json.dumps(d.get("mapping") or {}), db.now(), tid))
        else:
            db.run("INSERT INTO tuya_devices(id, name, key_enc, category, product_name, model, mapping, updated) "
                   "VALUES(?,?,?,?,?,?,?,?)", (tid, d.get("name"), security.encrypt(d["key"]), d.get("category"),
                                               d.get("product_name"), d.get("model"),
                                               json.dumps(d.get("mapping") or {}), db.now()))
        n += 1
    return n


def apply_home_hub_import(force=False):
    """Reprend ce que l'import home-hub a déposé : clés, association, auto-off, liaisons.
    Au démarrage : une seule fois. Relancé par l'import : sans écraser ce qui est déjà réglé."""
    if db.get_setting("tuya_import_applied") and not force:
        return False
    raw = security.get_secret("tuya_devices")
    if not raw:
        return False
    load_keys(json.loads(raw))
    hh = db.get_setting("import.home_hub.tuya") or {}
    for m in hh.get("map") or []:          # {id, mac, ip, version} issus de l'inventaire home-hub
        d = get(m.get("id"))
        if d and not d["mac"]:
            bind(m["id"], m.get("mac"), m.get("ip"), m.get("version"))
    for tid, conf in (hh.get("devices") or {}).items():
        d = get(tid)
        if d and isinstance(conf.get("auto_off"), dict) and conf["auto_off"] and not d["auto_off"]:
            try:
                set_auto_off(tid, conf["auto_off"])
            except ValueError:
                pass
    for l in hh.get("links") or []:
        try:
            add_link(l["a"]["uid"], str(l["a"]["dp"]), l["b"]["uid"], str(l["b"]["dp"]), l.get("id"))
        except (KeyError, ValueError):
            pass
    db.set_setting("tuya_import_applied", db.now())
    return True


# ==========================================================================
# Association et état
# ==========================================================================
def bind(tid, mac=None, ip=None, version=None):
    sets, params = [], []
    for k, v in (("mac", (mac or "").lower() or None), ("ip", ip), ("version", str(version) if version else None)):
        if v:
            sets.append(f"{k}=?")
            params.append(v)
    if sets:
        db.run(f"UPDATE tuya_devices SET {', '.join(sets)}, updated=? WHERE id=?", (*params, db.now(), tid))
    if mac:     # la fiche réseau sans nom choisi prend le nom Tuya (« wlan0 » ne dit rien à personne)
        d = get(tid)
        if d and d.get("name"):
            db.run("UPDATE devices SET name=? WHERE mac=? AND (name IS NULL OR name='')", (d["name"], mac.lower()))


def refresh_ips():
    """L'adresse IP suit la fiche de l'appareil (bail DHCP qui change)."""
    for d in all_devices():
        if d["mac"]:
            dev = registry.get(d["mac"])
            ip = next((a for a in (dev or {}).get("ips", []) if "." in a), None)
            if ip and ip != d["ip"]:
                db.run("UPDATE tuya_devices SET ip=? WHERE id=?", (ip, d["id"]))


def record_health(tid, ok: bool, error=None, dps=None, grace=180):
    """Renvoie (était_en_ligne, est_en_ligne). Hors ligne après `grace` secondes sans réponse."""
    d = get(tid)
    if not d:
        return None, None
    now = db.now()
    if ok:
        db.run("UPDATE tuya_devices SET online=1, last_ok=?, checks=checks+1, last_error=NULL"
               + (", dps=?, dps_at=?" if dps is not None else "") + " WHERE id=?",
               (now, *( [json.dumps(dps), now] if dps is not None else []), tid))
    else:
        db.run("UPDATE tuya_devices SET checks=checks+1, fails=fails+1, last_error=?, "
               "online=CASE WHEN ? - COALESCE(last_ok, 0) > ? THEN 0 ELSE online END WHERE id=?",
               (str(error or "pas de réponse")[:200], now, grace, tid))
    # premier contrôle : pas de « de nouveau joignable » pour un objet jamais vu
    return (d["online"] if d["checks"] else None), get(tid)["online"]


def merge_dps(tid, dps: dict):
    d = get(tid)
    if d:
        cur = {**d["dps"], **{str(k): v for k, v in dps.items()}}
        db.run("UPDATE tuya_devices SET dps=?, dps_at=?, online=1, last_ok=? WHERE id=?",
               (json.dumps(cur), db.now(), db.now(), tid))


# ==========================================================================
# Points de données utiles
# ==========================================================================
def switch_points(d):
    """{dp: code} des interrupteurs (switch, switch_1…, switch_led)."""
    return {str(k): m.get("code") for k, m in (d.get("mapping") or {}).items()
            if m.get("type") == "Boolean" and SWITCH_CODE.fullmatch(m.get("code") or "")}


def auto_off_pairs(d):
    """{dp interrupteur: dp minuterie} (switch_1 -> countdown_1)."""
    mapping = d.get("mapping") or {}
    by_code = {m.get("code"): k for k, m in mapping.items()}
    out = {}
    for k, m in mapping.items():
        c = m.get("code") or ""
        if m.get("type") == "Boolean" and AUTO_OFF_CODE.fullmatch(c):
            cd = by_code.get(c.replace("switch", "countdown", 1))
            if cd:
                out[str(k)] = str(cd)
    return out


def set_auto_off(tid, conf: dict):
    d = get(tid)
    pairs = auto_off_pairs(d)
    clean = {}
    for k, v in (conf or {}).items():
        v = int(v)
        if str(k) not in pairs or not 1 <= v <= 86400:
            raise ValueError("auto_off_invalid")
        clean[str(k)] = v
    db.run("UPDATE tuya_devices SET auto_off=?, updated=? WHERE id=?", (json.dumps(clean), db.now(), tid))
    return clean


# ==========================================================================
# Liaisons d'interrupteurs
# ==========================================================================
def links():
    return db.q("SELECT * FROM tuya_links ORDER BY created")


def add_link(a_id, a_dp, b_id, b_dp, lid=None):
    if (a_id, a_dp) == (b_id, b_dp):
        raise ValueError("link_same")
    for tid, dp in ((a_id, a_dp), (b_id, b_dp)):
        d = get(tid)
        if not d or dp not in switch_points(d):
            raise ValueError("link_invalid")
    for l in links():
        if {(l["a_id"], l["a_dp"]), (l["b_id"], l["b_dp"])} == {(a_id, a_dp), (b_id, b_dp)}:
            return l["id"]
    lid = lid or "l" + security.new_code(8).lower()
    db.run("INSERT INTO tuya_links(id, a_id, a_dp, b_id, b_dp, created) VALUES(?,?,?,?,?,?)",
           (lid, a_id, a_dp, b_id, b_dp, db.now()))
    return lid


def delete_link(lid):
    return db.run("DELETE FROM tuya_links WHERE id=?", (lid,))


def link_peers(tid, dp, all_links=None):
    """Tous les interrupteurs reliés à (tid, dp), directement ou par chaîne, sauf lui-même."""
    edges = [((l["a_id"], l["a_dp"]), (l["b_id"], l["b_dp"])) for l in (links() if all_links is None else all_links)]
    seen, todo = {(tid, dp)}, [(tid, dp)]
    while todo:
        cur = todo.pop()
        for a, b in edges:
            for x, y in ((a, b), (b, a)):
                if x == cur and y not in seen:
                    seen.add(y)
                    todo.append(y)
    seen.discard((tid, dp))
    return seen


def linked_dps(tid):
    return {e for l in links() for e_id, e in ((l["a_id"], l["a_dp"]), (l["b_id"], l["b_dp"])) if e_id == tid}


def watched_ids():
    ids = {d["id"] for d in all_devices() if d["auto_off"]}
    for l in links():
        ids |= {l["a_id"], l["b_id"]}
    return ids


def display_name(d):
    if d.get("mac"):
        dev = registry.get(d["mac"])
        if dev and dev.get("name"):
            return dev["name"]
    return d.get("name") or d["id"]


# ==========================================================================
# Réactivité : temps de réponse à chaque contrôle
# ==========================================================================
def record_latency(tid, ms, ok, via="poll"):
    now = db.now()
    db.run("INSERT INTO tuya_latency(tid, ts, ms, ok, via) VALUES(?,?,?,?,?)",
           (tid, now, round(ms, 1) if ms is not None else None, int(bool(ok)), via))
    if now % 3600 < 70:
        db.run("DELETE FROM tuya_latency WHERE ts < ?", (now - 35 * 86400,))


def _median(v):
    v = sorted(v)
    return round((v[len(v) // 2] + v[(len(v) - 1) // 2]) / 2, 1) if v else None


def latency_summary(days=7, bucket_h=6):
    """Par objet : dernier relevé, médianes 24 h / période, et médiane par tranche de bucket_h heures."""
    now = db.now()
    since = now - days * 86400
    bucket = bucket_h * 3600
    out = []
    for d in all_devices():
        if not d.get("key_enc"):
            continue
        rows = db.q("SELECT ts, ms, ok, via FROM tuya_latency WHERE tid=? AND ts>=? ORDER BY ts", (d["id"], since))
        if not rows:
            continue
        ok = [r for r in rows if r["ok"] and r["ms"] is not None]
        series = {}
        for r in rows:
            b = series.setdefault(r["ts"] // bucket * bucket, {"ms": [], "fails": 0})
            if r["ok"] and r["ms"] is not None:
                b["ms"].append(r["ms"])
            else:
                b["fails"] += 1
        last = rows[-1]
        out.append({"id": d["id"], "name": display_name(d), "category": d.get("category"),
                    "last": {"ts": last["ts"], "ms": last["ms"], "ok": bool(last["ok"]), "via": last["via"]},
                    "median_24h": _median([r["ms"] for r in ok if r["ts"] >= now - 86400]),
                    "median_period": _median([r["ms"] for r in ok]),
                    "first_day": _median([r["ms"] for r in ok if r["ts"] < since + 86400]),
                    "fails_24h": sum(1 for r in rows if not r["ok"] and r["ts"] >= now - 86400),
                    "checks": len(rows),
                    "series": [{"ts": k, "ms": _median(v["ms"]), "fails": v["fails"]} for k, v in sorted(series.items())]})
    return {"days": days, "bucket_h": bucket_h, "devices": sorted(out, key=lambda x: (x["category"] != "kg", x["name"].lower()))}
