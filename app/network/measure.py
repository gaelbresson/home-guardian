"""Mesures depuis le conteneur : ping (ICMP sans privilège, sinon TCP), DNS, HTTPS, débit, versions Free.

Le conteneur tourne sans aucune capacité (cap_drop ALL) : le ping passe par une socket ICMP
« datagramme », que Docker autorise par défaut (net.ipv4.ping_group_range). Si elle est refusée,
on mesure le temps d'ouverture d'une connexion TCP, ce qui suffit pour la latence et les pertes.
"""

import html
import os
import re
import socket
import statistics
import struct
import time
from email.utils import parsedate_to_datetime

import httpx

SPEED_URL = "http://test-debit.free.fr/1048576.rnd"   # fichier de test de Free (lu quelques secondes)
SPEED_URL_BIG = "http://test-debit.free.fr/10485760.rnd"   # 10 Mo : relevés réguliers du journal des coupures
FEEDS = ["https://dev.freebox.fr/blog/?feed=rss2",
         "https://dev.freebox.fr/blog/?s=player&feed=rss2",
         "https://dev.freebox.fr/blog/?s=r%C3%A9p%C3%A9teur&feed=rss2"]
TCP_PORTS = (443, 80, 53, 6668, 8008, 8009, 8080, 554, 62078, 22)
_fw_cache = {"t": 0, "posts": []}


# ---------------------------------------------------------------- ping
def _checksum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


def icmp_ping(ip, count=10, interval=0.5, timeout=1.0):
    """Liste des temps de réponse en ms (None = perdu). Lève PermissionError si l'ICMP est interdit."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    sock.settimeout(timeout)
    out = []
    try:
        for seq in range(1, count + 1):
            payload = struct.pack("!d", time.perf_counter()) + b"home-guardian"
            hdr = struct.pack("!BBHHH", 8, 0, 0, 0, seq)
            pkt = struct.pack("!BBHHH", 8, 0, _checksum(hdr + payload), 0, seq) + payload
            t0 = time.perf_counter()
            sock.sendto(pkt, (ip, 0))
            rtt = None
            while True:
                left = timeout - (time.perf_counter() - t0)
                if left <= 0:
                    break
                sock.settimeout(left)
                try:
                    data, _ = sock.recvfrom(1024)
                except socket.timeout:
                    break
                if len(data) >= 8 and data[0] == 0 and struct.unpack("!H", data[6:8])[0] == seq:
                    rtt = round((time.perf_counter() - t0) * 1000, 1)
                    break
            out.append(rtt)
            if seq < count:
                time.sleep(max(0.0, interval - (time.perf_counter() - t0)))
    finally:
        sock.close()
    return out


def tcp_connect(ip, port, timeout=1.5):
    t = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return round((time.perf_counter() - t) * 1000, 1)
    except ConnectionRefusedError:      # un refus répond aussi vite qu'une acceptation : c'est une mesure
        return round((time.perf_counter() - t) * 1000, 1)
    except OSError:
        return None


def tcp_ping(ip, count=10, ports=TCP_PORTS, interval=0.5):
    port = next((p for p in ports if tcp_connect(ip, p, 1.0) is not None), None)
    if port is None:
        return None, [None] * count
    res = []
    for i in range(count):
        res.append(tcp_connect(ip, port))
        if i < count - 1:
            time.sleep(interval)
    return port, res


def ping(ip, count=10, ports=TCP_PORTS):
    """{"method": "icmp"|"tcp", "port": ?, **stats}. ICMP d'abord ; TCP si interdit ou sans réponse."""
    try:
        rtts = icmp_ping(ip, count)
        if any(r is not None for r in rtts):
            return {"method": "icmp", **stats(rtts)}
    except OSError:
        rtts = None
    port, rt = tcp_ping(ip, count, ports)
    if port is not None:
        return {"method": "tcp", "port": port, **stats(rt)}
    return {"method": "icmp" if rtts is not None else "none", **stats(rtts or [None] * count)}


def stats(rtts):
    ok = [r for r in rtts if r is not None]
    n = len(rtts)
    s = {"sent": n, "received": len(ok), "loss_pct": round(100 * (n - len(ok)) / n, 1) if n else 100.0, "series": rtts}
    if ok:
        srt = sorted(ok)
        s.update(min=srt[0], avg=round(statistics.mean(ok), 1), max=srt[-1],
                 p95=srt[min(len(srt) - 1, int(round(0.95 * (len(srt) - 1))))],
                 jitter=round(statistics.mean(abs(a - b) for a, b in zip(ok, ok[1:])), 1) if len(ok) > 1 else 0.0)
    return s


# ---------------------------------------------------------------- Internet
def dns(name):
    t = time.perf_counter()
    try:
        socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)
        return round((time.perf_counter() - t) * 1000, 1)
    except OSError:
        return None


def https(url):
    t = time.perf_counter()
    try:
        r = httpx.get(url, timeout=6, follow_redirects=False)
        return round((time.perf_counter() - t) * 1000), r.status_code
    except httpx.HTTPError as e:
        return None, type(e).__name__


def download(seconds=6, url=SPEED_URL):
    """Débit descendant en Mbit/s, mesuré sur un fichier de test de Free."""
    t, n = time.time(), 0
    try:
        with httpx.stream("GET", url, timeout=8) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes(256 * 1024):
                n += len(chunk)
                if time.time() - t > seconds:
                    break
    except httpx.HTTPError:
        if not n:
            return None
    el = time.time() - t
    return round(n * 8 / el / 1e6, 1) if el > 0 else None


# ---------------------------------------------------------------- versions publiées par Free
def ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or ""))


def latest_posts():
    if time.time() - _fw_cache["t"] < 6 * 3600 and _fw_cache["posts"]:
        return _fw_cache["posts"]
    posts, seen = [], set()
    for url in FEEDS:
        try:
            xml = httpx.get(url, timeout=8).text
        except httpx.HTTPError:
            continue
        for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
            title = html.unescape((re.search(r"<title>(.*?)</title>", it, re.S) or [None, ""])[1]).strip()
            m = re.search(r"Mise à jour du (.+?) (\d+(?:\.\d+)+)\s*$", title)
            if not m or title in seen:
                continue
            seen.add(title)
            link = (re.search(r"<link>(.*?)</link>", it) or [None, ""])[1]
            try:
                date = parsedate_to_datetime(re.search(r"<pubDate>(.*?)</pubDate>", it).group(1)).timestamp()
            except Exception:
                date = None
            posts.append({"product": m.group(1), "version": m.group(2), "date": date, "link": link})
    if posts:
        _fw_cache.update(t=time.time(), posts=posts)
    return posts


def latest_for(posts, kind, model=""):
    """kind : server (modèle « Delta »…), repeater, player (« Delta » / « Mini » / « Revolution » / « Pop »)."""
    def match(p):
        prod = p["product"]
        if kind == "repeater":
            return "répéteur" in prod.lower()
        if kind == "server":
            if "Freebox Server" not in prod:
                return False
            par = re.search(r"\((.*?)\)", prod)
            return not par or model.lower() in par.group(1).lower()
        if kind == "player":
            if "Player" not in prod:
                return False
            alias = {"Delta": ("delta", "devialet"), "Mini": ("mini",), "Revolution": ("révolution", "revolution"),
                     "Pop": ("pop",)}.get(model, (model.lower(),))
            return any(a in prod.lower() for a in alias)
        return False
    c = [p for p in posts if match(p)]
    return max(c, key=lambda p: ver(p["version"])) if c else None


class Net:
    """Point d'accès unique aux mesures : les tests le remplacent par une version simulée."""
    ping = staticmethod(ping)
    dns = staticmethod(dns)
    https = staticmethod(https)
    download = staticmethod(download)
    latest_posts = staticmethod(latest_posts)


def host_ip():
    return os.environ.get("HG_HOST_IP", "")
