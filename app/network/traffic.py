"""Trafic : relevés Wi-Fi par appareil (compteurs des stations) et historiques RRD de la Freebox.

Convention : up = l'appareil envoie, down = l'appareil reçoit.
Stations Wi-Fi : rx_bytes = reçus par la box depuis la station (up), tx_bytes = envoyés à la station (down).
Ports Ethernet (RRD « switch ») : rx_N = reçu par la box (up), tx_N = émis (down).
"""

import threading
import time

from .. import db

KEEP_S = 7 * 86400
BUCKET = 900
NIGHT_HOURS = range(1, 6)        # 01:00 → 05:59, heure locale
_last: dict[str, tuple] = {}     # mac -> (ts, up, down) : dernier relevé des compteurs cumulés
_lock = threading.Lock()


def record(stations, now=None, every=300):
    """Transforme les compteurs cumulés des stations en volumes par intervalle."""
    now = int(now or time.time())
    rows = []
    with _lock:
        for st in stations or []:
            mac = (st.get("mac") or "").lower()
            if not mac:
                continue
            up, down = int(st.get("rx_bytes") or 0), int(st.get("tx_bytes") or 0)
            prev = _last.get(mac)
            _last[mac] = (now, up, down)
            if not prev:
                continue
            dt = now - prev[0]
            if dt <= 0 or dt > 3 * every:
                continue                          # trou dans les relevés : on ne devine pas
            d_up, d_down = up - prev[1], down - prev[2]
            rows.append((mac, now, dt, up if d_up < 0 else d_up, down if d_down < 0 else d_down))   # remise à zéro
        for mac in [m for m, v in _last.items() if now - v[0] > KEEP_S]:
            del _last[mac]
    with db.transaction():
        c = db.connect()
        c.executemany("INSERT INTO traffic(mac, ts, dt, up, down) VALUES(?,?,?,?,?)", rows)
        c.execute("DELETE FROM traffic WHERE ts < ?", (now - KEEP_S,))
    return len(rows)


def _bucketize(points):
    acc = {}
    for t, up, down in points:
        b = int(t) // BUCKET * BUCKET
        a = acc.setdefault(b, [0.0, 0.0, 0])
        a[0] += up
        a[1] += down
        a[2] += 1
    return [[b, round(u / n), round(d / n)] for b, (u, d, n) in sorted(acc.items())]


def device(mac, hours=72):
    rows = db.q("SELECT ts, dt, up, down FROM traffic WHERE mac=? AND ts>=? ORDER BY ts", (mac, time.time() - hours * 3600))
    rates = [(r["ts"], r["up"] * 8 / r["dt"], r["down"] * 8 / r["dt"]) for r in rows if r["dt"]]
    return {"mac": mac, "hours": hours, "points": _bucketize(rates),
            "totals": {"up": sum(r["up"] for r in rows), "down": sum(r["down"] for r in rows)},
            "first": rows[0]["ts"] if rows else None}


def top(hours=24, limit=10):
    return db.q("SELECT mac, SUM(up) AS up, SUM(down) AS down FROM traffic WHERE ts>=? GROUP BY mac "
                "ORDER BY SUM(up)+SUM(down) DESC LIMIT ?", (time.time() - hours * 3600, limit))


def night_uploads(hours=24):
    out = {}
    for r in db.q("SELECT mac, ts, up FROM traffic WHERE ts>=?", (time.time() - hours * 3600,)):
        if time.localtime(r["ts"]).tm_hour in NIGHT_HOURS:
            out[r["mac"]] = out.get(r["mac"], 0) + r["up"]
    return out


async def _rrd(fb, dbname, fields, hours):
    end = int(time.time())
    res = await fb.request("POST", "/rrd/", {"db": dbname, "date_start": end - hours * 3600, "date_end": end,
                                             "fields": ["time"] + fields})
    return (res or {}).get("data") or []


async def wan(fb, hours=72):
    rows = await _rrd(fb, "net", ["rate_up", "rate_down"], hours)
    pts = [(r["time"], (r.get("rate_up") or 0) * 8, (r.get("rate_down") or 0) * 8) for r in rows if "time" in r]
    return {"hours": hours, "points": _bucketize(pts)}


async def ports(fb, hours=72):
    fields = [f"{d}_{i}" for i in range(1, 5) for d in ("rx", "tx")]
    rows = await _rrd(fb, "switch", fields, hours)
    out = []
    for i in range(1, 5):
        pts = [(r["time"], (r.get(f"rx_{i}") or 0) * 8, (r.get(f"tx_{i}") or 0) * 8)
               for r in rows if "time" in r and (f"rx_{i}" in r or f"tx_{i}" in r)]
        if any(u or d for _, u, d in pts):
            out.append({"port": i, "points": _bucketize(pts)})
    return {"hours": hours, "ports": out}
