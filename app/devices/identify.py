"""Carte d'identité des appareils (moteur repris de freebox-audit).

Deux sources :
  1. passive  : ce que la Freebox sait (type, noms annoncés par DHCP / NetBIOS /
                mDNS / UPnP, fabricant, Wi-Fi : bande, signal, norme, débit…)
  2. active   : sondage léger de l'appareil sur le réseau local (ports courants,
                bannières SSH/FTP/HTTP/RTSP, certificat TLS, description UPnP,
                mDNS unicast, NetBIOS). Lecture seule : aucune authentification,
                aucune commande envoyée.
Les déductions (type, système, usages) sont des estimations, signalées comme telles.
"""

import concurrent.futures as cf
import json
import os
import re
import secrets
import socket
import ssl
import struct
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET


PROBE_MAX_AGE = 24 * 3600
TIMEOUT = 0.8

PORTS = {
    21: "FTP", 22: "SSH", 23: "Telnet", 53: "DNS", 80: "HTTP", 139: "NetBIOS",
    443: "HTTPS", 445: "Partage Windows (SMB)", 515: "Impression (LPD)",
    548: "Partage Apple (AFP)", 554: "Flux vidéo (RTSP)", 631: "Impression (IPP)",
    1400: "Sonos", 1883: "MQTT (domotique)", 3389: "Bureau à distance (RDP)",
    5000: "HTTP (DSM / UPnP)", 5001: "HTTPS (DSM)", 5900: "VNC",
    6053: "ESPHome (API native)", 6668: "Tuya (domotique)", 7000: "AirPlay", 8000: "HTTP", 8008: "Google Cast",
    8009: "Google Cast", 8080: "HTTP", 8096: "Jellyfin / Emby", 8123: "Home Assistant",
    8443: "HTTPS", 8883: "MQTT TLS", 9100: "Impression directe (JetDirect)",
    32400: "Plex", 49152: "UPnP", 62078: "Service Apple (iPhone / iPad)",
}
HTTP_PORTS = {80, 1400, 5000, 7000, 8000, 8008, 8080, 8096, 8123, 32400, 49152}
TLS_PORTS = {443, 5001, 8443}
BANNER_PORTS = {21, 22, 23}

TYPE_LABEL = {
    "workstation": "Ordinateur fixe", "laptop": "Ordinateur portable",
    "smartphone": "Smartphone", "tablet": "Tablette", "printer": "Imprimante",
    "vg_console": "Console de jeux", "television": "Téléviseur", "nas": "NAS (stockage)",
    "ip_camera": "Caméra IP", "ip_phone": "Téléphone IP", "freebox_player": "Freebox Player",
    "freebox_hd": "Freebox HD", "networking_device": "Équipement réseau",
    "multimedia_device": "Appareil multimédia", "speaker": "Enceinte connectée",
    "iot": "Objet connecté (domotique)", "server": "Serveur", "cast": "Clé / boîtier de streaming",
    "other": "Autre",
}

# (regex sur les noms, type, système / famille, poids)
NAME_RULES = [
    (r"iphone", "smartphone", "iOS", 5), (r"ipad", "tablet", "iPadOS", 5),
    (r"macbook", "laptop", "macOS", 5), (r"\bimac|mac-?mini|mac-?studio|mac-?pro", "workstation", "macOS", 5),
    (r"apple-?tv", "multimedia_device", "tvOS", 5), (r"apple-?watch", "other", "watchOS", 4),
    (r"galaxy|sm-[agnstf]\d", "smartphone", "Android", 4), (r"^android[-_]", "smartphone", "Android", 4),
    (r"pixel|redmi|oneplus|huawei|honor|oppo|xiaomi|poco", "smartphone", "Android", 3),
    (r"^desktop-[a-z0-9]{5,}", "workstation", "Windows", 5), (r"^laptop-[a-z0-9]{5,}", "laptop", "Windows", 5),
    (r"surface", "laptop", "Windows", 3),
    (r"raspberry|raspberrypi|^rpi", "server", "Linux (Raspberry Pi OS)", 5),
    (r"chromecast|google-?home|nest-?(mini|hub|audio)", "cast", "Google Cast", 5),
    (r"echo|alexa|kindle|fire-?tv", "speaker", "Fire OS", 4),
    (r"sonos", "speaker", None, 5), (r"bose|denon|marantz|yamaha|harman", "speaker", None, 3),
    (r"ps[345]\b|playstation", "vg_console", None, 5), (r"xbox", "vg_console", None, 5),
    (r"nintendo|switch", "vg_console", None, 4),
    (r"freebox[-_ ]?player|freebox[-_ ]?(pop|delta|ultra|mini|revolution)", "freebox_player", None, 5),
    (r"tv|bravia|webos|tizen|smart-?tv|lgwebostv|samsung-?tv|philips-?tv", "television", None, 3),
    (r"^(hp|epson|canon|brother|lexmark|xerox|kyocera|ricoh)", "printer", None, 4),
    (r"printer|imprimante|officejet|deskjet|laserjet|envy", "printer", None, 4),
    (r"ds\d{3,4}|diskstation|synology|qnap|nas", "nas", None, 4),
    (r"cam|camera|ipc|dvr|nvr|reolink|hikvision|dahua|tapo-?c|ezviz|arlo", "ip_camera", None, 4),
    (r"esp[-_]?[0-9a-f]{4,}|espressif|tasmota|shelly|esphome|tuya|sonoff|zigbee|hue|netatmo|thermostat|tado|^lwip\d*\b|\blwip\d",
     "iot", None, 4),                 # « lwip0 » : pile réseau des modules Tuya / Beken
    (r"router|switch|repeater|repeteur|ap-|unifi|tp-?link|netgear|mesh|powerline|cpl|devolo",
     "networking_device", None, 3),
]
VENDOR_RULES = [
    (r"apple", None, "Apple (iOS / macOS)", 2), (r"samsung", None, None, 1),
    (r"espressif", "iot", "Micro-contrôleur ESP (domotique)", 3), (r"raspberry", "server", "Linux", 3),
    (r"synology|qnap|western digital|seagate", "nas", None, 3), (r"sonos", "speaker", None, 4),
    (r"amazon", "speaker", "Fire OS", 2), (r"google", "cast", None, 2),
    (r"nintendo|sony interactive|microsoft.*xbox", "vg_console", None, 3),
    (r"hewlett|epson|canon|brother|lexmark|xerox|kyocera", "printer", None, 3),
    (r"hikvision|dahua|reolink|axis|ezviz|tp-link.*tapo", "ip_camera", None, 3),
    (r"tuya|shelly|sonoff|itead|signify|philips lighting|netatmo|tado|xiaomi.*iot|lumi", "iot", None, 4),   # > type Freebox (3)
    (r"freebox", "freebox_player", None, 4), (r"intel|realtek|dell|lenovo|asustek|micro-star|gigabyte",
                                              "workstation", None, 1),
    (r"ubiquiti|tp-link|netgear|devolo|zyxel|cisco|mikrotik|d-link|tenda", "networking_device", None, 2),
]
PORT_RULES = {
    9100: ("printer", "Impression", 4), 631: ("printer", "Impression", 3), 515: ("printer", "Impression", 3),
    554: ("ip_camera", "Flux vidéo (caméra / enregistreur)", 4), 8009: ("cast", "Diffusion Google Cast", 5),
    8008: ("cast", "Diffusion Google Cast", 3), 1400: ("speaker", "Enceinte Sonos", 5),
    7000: (None, "Réception AirPlay", 0), 62078: ("smartphone", "Appareil Apple mobile", 4),
    445: (None, "Partage de fichiers Windows", 0), 548: (None, "Partage de fichiers Apple", 0),
    3389: ("workstation", "Bureau à distance Windows", 3), 5900: (None, "Contrôle à distance (VNC)", 0),
    5000: ("nas", "Interface d'administration (DSM ?)", 1), 5001: ("nas", "Interface d'administration (DSM ?)", 2),
    32400: ("server", "Serveur multimédia Plex", 3), 8096: ("server", "Serveur multimédia Jellyfin / Emby", 3),
    8123: ("server", "Domotique Home Assistant", 4), 1883: (None, "Domotique (MQTT)", 0),
    8883: (None, "Domotique (MQTT)", 0), 6668: ("iot", "Objet connecté Tuya", 4), 6053: ("iot", "Module ESPHome", 5),
    53: ("networking_device", "Serveur DNS", 1), 22: (None, "Accès à distance SSH", 0),
}
MDNS_SERVICES = {
    "_airplay": ("Réception AirPlay (vidéo)", None), "_raop": ("Réception AirPlay (audio)", None),
    "_googlecast": ("Diffusion Google Cast", "cast"), "_ipp": ("Impression", "printer"),
    "_ipps": ("Impression", "printer"), "_printer": ("Impression", "printer"),
    "_pdl-datastream": ("Impression", "printer"), "_scanner": ("Numérisation", "printer"),
    "_uscan": ("Numérisation", "printer"), "_smb": ("Partage de fichiers", None),
    "_afpovertcp": ("Partage de fichiers Apple", None), "_hap": ("Accessoire HomeKit", "iot"),
    "_homekit": ("Accessoire HomeKit", "iot"), "_matter": ("Objet Matter", "iot"),
    "_sonos": ("Enceinte Sonos", "speaker"), "_spotify-connect": ("Lecture Spotify Connect", None),
    "_companion-link": ("Appareil Apple", None), "_device-info": (None, None),
    "_sleep-proxy": ("Concentrateur Apple", None), "_esphomelib": ("Module ESPHome", "iot"),
    "_hue": ("Pont Philips Hue", "iot"), "_home-assistant": ("Home Assistant", "server"),
    "_ssh": ("Accès SSH", None), "_sftp-ssh": ("Accès SFTP", None), "_http": (None, None),
    "_workstation": ("Ordinateur", None), "_adisk": ("Sauvegarde Time Machine", "nas"),
    "_daap": ("Partage de musique", None), "_amzn-wplay": ("Appareil Amazon", "speaker"),
}
NAME_SOURCES = {"dhcp": "DHCP", "netbios": "NetBIOS (Windows)", "mdns": "mDNS (Bonjour)",
                "mdns_srv": "service mDNS", "upnp": "UPnP", "wsd": "WSD (Windows)"}


# ==========================================================================
# Sondage actif
# ==========================================================================
def _tcp_open(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=TIMEOUT):
            return True
    except OSError:
        return False


def _banner(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=1.5) as s:
            s.settimeout(1.5)
            data = s.recv(256)
        txt = data.decode("latin-1", "replace")
        txt = re.sub(r"\xff[\xfb-\xfe].", "", txt)  # négociation telnet
        return re.sub(r"[^\x20-\x7e]+", " ", txt).strip()[:120] or None
    except OSError:
        return None


def _http(ip, port, path="/", tls=False, limit=65536):
    url = f"{'https' if tls else 'http'}://{ip}:{port}{path}"
    ctx = None
    if tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "freebox-audit/2 (inventaire local)"})
    try:
        with urllib.request.urlopen(req, timeout=2.5, context=ctx) as r:
            return r.status, dict(r.headers), r.read(limit).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), ""
    except Exception:
        return None, {}, ""


def _title(body):
    m = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.I | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:100] if m else None


def _tls_cert(ip, port):
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, port), timeout=1.5) as raw:
            with ctx.wrap_socket(raw, server_hostname=ip) as s:
                der = s.getpeercert(binary_form=True)
        pem = ssl.DER_cert_to_PEM_cert(der)
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
            f.write(pem)
            path = f.name
        try:
            info = ssl._ssl._test_decode_cert(path)  # API interne CPython, best effort
        finally:
            os.unlink(path)
        flat = lambda seq: {k: v for rdn in seq or () for k, v in rdn}
        subj, iss = flat(info.get("subject")), flat(info.get("issuer"))
        return {"cn": subj.get("commonName"), "org": subj.get("organizationName"),
                "issuer": iss.get("organizationName") or iss.get("commonName"),
                "expires": info.get("notAfter")}
    except Exception:
        return None


def _upnp_xml(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    out = {}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("friendlyName", "manufacturer", "modelName", "modelNumber", "modelDescription",
                   "softwareVersion", "firmwareVersion", "deviceType", "displayVersion") \
                and el.text and tag not in out:
            out[tag] = el.text.strip()[:100]
    return out or None


def _rtsp(ip):
    try:
        with socket.create_connection((ip, 554), timeout=1.5) as s:
            s.settimeout(1.5)
            s.sendall(f"OPTIONS rtsp://{ip}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
            data = s.recv(1024).decode("latin-1", "replace")
        m = re.search(r"^Server:\s*(.+)$", data, re.I | re.M)
        return m.group(1).strip()[:80] if m else None
    except OSError:
        return None


# ---- NetBIOS (UDP 137, requête NBSTAT) ------------------------------------
def _netbios(ip):
    tid = secrets.randbits(16)
    name = b"\x20" + b"CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" + b"\x00"
    pkt = struct.pack(">HHHHHH", tid, 0, 1, 0, 0, 0) + name + struct.pack(">HH", 0x21, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.2)
            s.sendto(pkt, (ip, 137))
            data, _ = s.recvfrom(2048)
        off = 12 + len(name) + 4 + 4 + 2 + 2  # en-tête + nom + type/classe + TTL + longueur
        n = data[off]
        names, group = [], None
        for i in range(n):
            e = data[off + 1 + i * 18: off + 1 + (i + 1) * 18]
            nm = e[:15].decode("latin-1").strip()
            suffix, flags = e[15], struct.unpack(">H", e[16:18])[0]
            if flags & 0x8000:
                group = group or nm
            elif suffix == 0x00 and nm not in names:
                names.append(nm)
        return {"name": names[0] if names else None, "workgroup": group} if names or group else None
    except (OSError, IndexError, struct.error):
        return None


# ---- mDNS unicast (UDP 5353) -----------------------------------------------
def _dns_name(data, off):
    labels, jumped, end = [], False, None
    for _ in range(64):
        ln = data[off]
        if ln == 0:
            off += 1
            break
        if ln & 0xC0 == 0xC0:
            ptr = struct.unpack(">H", data[off:off + 2])[0] & 0x3FFF
            if not jumped:
                end = off + 2
            jumped, off = True, ptr
            continue
        labels.append(data[off + 1: off + 1 + ln].decode("utf-8", "replace"))
        off += 1 + ln
    return ".".join(labels), (end if jumped else off)


def _mdns_query(ip, names):
    q = b"".join(b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\x00"
                 + struct.pack(">HH", 12, 1) for n in names)
    pkt = struct.pack(">HHHHHH", secrets.randbits(16), 0, len(names), 0, 0, 0) + q
    recs = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.2)
            s.sendto(pkt, (ip, 5353))
            data, _ = s.recvfrom(9000)
        qd, an, ns, ar = struct.unpack(">HHHH", data[4:12])
        off = 12
        for _ in range(qd):
            _, off = _dns_name(data, off)
            off += 4
        for _ in range(an + ns + ar):
            name, off = _dns_name(data, off)
            rtype, _, _, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            rd = data[off:off + rdlen]
            if rtype == 12:
                recs.append(("PTR", name, _dns_name(data, off)[0]))
            elif rtype == 16:
                txt, i = {}, 0
                while i < len(rd):
                    ln = rd[i]
                    kv = rd[i + 1:i + 1 + ln].decode("utf-8", "replace")
                    k, _, v = kv.partition("=")
                    if k:
                        txt[k.lower()] = v[:80]
                    i += 1 + ln
                recs.append(("TXT", name, txt))
            elif rtype == 33:
                recs.append(("SRV", name, struct.unpack(">HHH", rd[:6])[2]))
            off += rdlen
    except (OSError, IndexError, struct.error):
        pass
    return recs


def _mdns(ip):
    recs = _mdns_query(ip, ["_services._dns-sd._udp.local"])
    types = sorted({r[2] for r in recs if r[0] == "PTR" and r[1].startswith("_services")})[:12]
    if not types:
        return None
    recs += _mdns_query(ip, types)
    instances, txt = {}, {}
    for kind, name, val in recs:
        if kind == "PTR" and not name.startswith("_services"):
            instances.setdefault(name, []).append(val)
        elif kind == "TXT":
            txt[name] = val
    services = []
    for t in types:
        stype = t.split(".")[0]
        insts = instances.get(t, [])
        services.append({"type": stype, "proto": t.split(".")[1] if "." in t else "",
                         "instance": insts[0].split("._")[0] if insts else None,
                         "txt": txt.get(insts[0], {}) if insts else {}})
    return services


# ---- Sondage complet ---------------------------------------------------------
def probe(ip):
    started = time.time()
    with cf.ThreadPoolExecutor(32) as ex:
        res = dict(zip(PORTS, ex.map(lambda p: _tcp_open(ip, p), PORTS)))
    open_ports = sorted(p for p, ok in res.items() if ok)
    services = []
    for p in open_ports:
        svc = {"port": p, "service": PORTS[p]}
        if p in BANNER_PORTS:
            svc["banner"] = _banner(ip, p)
        elif p in HTTP_PORTS:
            st, hd, body = _http(ip, p, "/")
            svc.update({"status": st, "server": hd.get("Server") or hd.get("server"),
                        "title": _title(body)})
        elif p in TLS_PORTS:
            svc["cert"] = _tls_cert(ip, p)
            st, hd, body = _http(ip, p, "/", tls=True)
            svc.update({"status": st, "server": hd.get("Server") or hd.get("server"),
                        "title": _title(body)})
        elif p == 554:
            svc["server"] = _rtsp(ip)
        services.append(svc)

    # Descriptions spécifiques (lecture seule)
    extra = {}
    if 1400 in open_ports:
        st, _, body = _http(ip, 1400, "/xml/device_description.xml")
        extra["upnp"] = _upnp_xml(body) if st == 200 else None
    for p in (80, 49152, 5000):
        if p in open_ports and not extra.get("upnp"):
            for path in ("/description.xml", "/rootDesc.xml", "/upnp/desc.xml"):
                st, _, body = _http(ip, p, path)
                if st == 200 and "<root" in body:
                    extra["upnp"] = _upnp_xml(body)
                    break
    if 8008 in open_ports:
        st, _, body = _http(ip, 8008, "/setup/eureka_info?params=name,build_info,device_info")
        if st == 200:
            try:
                j = json.loads(body)
                extra["cast"] = {"name": j.get("name"),
                                 "version": (j.get("build_info") or {}).get("cast_build_revision")
                                 or j.get("cast_build_revision") or j.get("build_version"),
                                 "model": (j.get("device_info") or {}).get("model_name")}
            except ValueError:
                pass
    if 32400 in open_ports:
        st, _, body = _http(ip, 32400, "/identity")
        m = re.search(r'version="([^"]+)"', body or "")
        if m:
            extra["plex_version"] = m.group(1)
    if 8096 in open_ports:
        st, _, body = _http(ip, 8096, "/System/Info/Public")
        try:
            j = json.loads(body)
            extra["jellyfin"] = {"name": j.get("ServerName"), "version": j.get("Version"),
                                 "product": j.get("ProductName")}
        except ValueError:
            pass
    if 80 in open_ports:
        st, _, body = _http(ip, 80, "/shelly")
        if st == 200 and body.strip().startswith("{"):
            try:
                j = json.loads(body)
                extra["shelly"] = {"model": j.get("model") or j.get("type") or j.get("app"),
                                   "version": j.get("fw") or j.get("ver") or j.get("fw_id")}
            except ValueError:
                pass
    return {
        "ip": ip, "ts": int(time.time()), "duration": round(time.time() - started, 1),
        "open_ports": open_ports, "services": services, "extra": extra,
        "netbios": _netbios(ip), "mdns": _mdns(ip),
    }


def first_ipv4(ips):
    return next((a for a in ips or [] if re.match(r"^\d+\.\d+\.\d+\.\d+$", a)), None)


# ==========================================================================
# Synthèse : carte d'identité
# ==========================================================================
def is_random_mac(mac):
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError:
        return False


def _signal_label(db):
    if db is None:
        return None
    v = -abs(int(db))
    q = "excellent" if v >= -55 else "bon" if v >= -67 else "moyen" if v >= -75 else "faible"
    return f"{v} dBm ({q})"


def build_profile(mac, host, station, reg, probe_res, traffic_totals):
    host, station, reg, pr = host or {}, station or {}, reg or {}, probe_res or {}
    scores, reasons, os_votes, usages, versions, risks = {}, {}, {}, [], [], []
    model = None

    def vote(t, w, why):
        if t:
            scores[t] = scores.get(t, 0) + w
            reasons.setdefault(t, []).append(why)

    def os_vote(o, w):
        if o:
            os_votes[o] = os_votes.get(o, 0) + w

    def use(u):
        if u and u not in usages:
            usages.append(u)

    # --- Noms
    names = []
    for n in host.get("names") or []:
        if n.get("name") and (n["name"], n.get("source")) not in [(x["name"], x["source"]) for x in names]:
            names.append({"name": n["name"], "source": NAME_SOURCES.get(n.get("source"), n.get("source") or "?")})
    if station.get("hostname") and station["hostname"] not in [x["name"] for x in names]:
        names.append({"name": station["hostname"], "source": "Wi-Fi"})
    nb = pr.get("netbios") or {}
    if nb.get("name") and nb["name"] not in [x["name"] for x in names]:
        names.append({"name": nb["name"], "source": "NetBIOS (sondage)"})
    all_names = " ".join([host.get("primary_name") or ""] + [x["name"] for x in names]).lower()

    # --- Type déclaré par la Freebox
    ht = host.get("host_type")
    if ht and ht != "other":
        vote(ht, 3, "type déclaré dans Freebox OS")
    for rx, t, o, w in NAME_RULES:
        if re.search(rx, all_names):
            vote(t, w, "nom de l'appareil")
            os_vote(o, w)
    vendor = host.get("vendor_name") or ""
    for rx, t, o, w in VENDOR_RULES:
        if re.search(rx, vendor, re.I):
            vote(t, w, "fabricant")
            os_vote(o, w)

    # --- Services ouverts
    for p in pr.get("open_ports") or []:
        if p in PORT_RULES:
            t, u, w = PORT_RULES[p]
            vote(t, w, f"port {p} ouvert")
            use(u)
    for s in pr.get("services") or []:
        b = (s.get("banner") or "") + " " + (s.get("server") or "")
        m = re.search(r"SSH-[\d.]+-(\S+)", b)
        if m:
            versions.append(f"SSH : {m.group(1)}")
            if re.search(r"ubuntu|debian|raspbian", b, re.I):
                os_vote("Linux (" + re.search(r"ubuntu|debian|raspbian", b, re.I).group(0).capitalize() + ")", 4)
            elif "dropbear" in b.lower():
                os_vote("Linux embarqué", 3)
            elif "openssh" in b.lower():
                os_vote("Linux / Unix", 1)
        if s.get("server") and s["port"] != 22:
            versions.append(f"Serveur web (port {s['port']}) : {s['server']}")
            if re.search(r"microsoft|iis", s["server"], re.I):
                os_vote("Windows", 3)
            if re.search(r"airtunes", s["server"], re.I):
                os_vote("Apple (iOS / macOS / tvOS)", 3)
        if s.get("title"):
            t = s["title"].lower()
            if "synology" in t or "diskstation" in t:
                vote("nas", 5, "page d'administration Synology")
                model = model or s["title"]
            elif "qnap" in t:
                vote("nas", 5, "page d'administration QNAP")
            elif "home assistant" in t:
                vote("server", 4, "Home Assistant")
            elif re.search(r"printer|imprimante|hp |epson|brother|canon", t):
                vote("printer", 4, "page web d'imprimante")
                model = model or s["title"]
            elif re.search(r"camera|ipc|nvr|dvr|hikvision|dahua|reolink", t):
                vote("ip_camera", 4, "page web de caméra")
        if s.get("cert") and (s["cert"].get("org") or s["cert"].get("cn")):
            c = s["cert"]
            versions.append(f"Certificat TLS (port {s['port']}) : {c.get('cn') or ''} "
                            f"{('— ' + c['org']) if c.get('org') else ''}".strip())
        if s["port"] == 554 and s.get("server"):
            versions.append(f"RTSP : {s['server']}")

    ex = pr.get("extra") or {}
    up = ex.get("upnp") or {}
    if up:
        parts = []
        for x in (up.get("manufacturer"), up.get("modelName"), up.get("modelNumber")):
            if x and not any(x.lower() in q.lower() for q in parts):
                parts = [q for q in parts if q.lower() not in x.lower()] + [x]
        model = " ".join(parts) or model
        if up.get("softwareVersion") or up.get("firmwareVersion") or up.get("displayVersion"):
            versions.append("Micrologiciel : " + (up.get("displayVersion") or up.get("softwareVersion")
                                                  or up.get("firmwareVersion")))
        dt = (up.get("deviceType") or "").lower()
        if "mediarenderer" in dt or "zoneplayer" in dt:
            vote("speaker" if "zoneplayer" in dt else "multimedia_device", 4, "description UPnP")
            use("Lecture multimédia (UPnP / DLNA)")
        elif "mediaserver" in dt:
            vote("nas", 2, "description UPnP")
            use("Serveur multimédia (DLNA)")
        elif "internetgatewaydevice" in dt:
            vote("networking_device", 5, "description UPnP")
            use("Routeur")
        elif "printer" in dt:
            vote("printer", 5, "description UPnP")
        elif "basic" in dt and "hue" in (up.get("modelName") or "").lower():
            vote("iot", 5, "pont Philips Hue")
    if ex.get("cast"):
        c = ex["cast"]
        vote("cast", 5, "Google Cast")
        model = model or c.get("model")
        if c.get("version"):
            versions.append(f"Google Cast : {c['version']}")
    if ex.get("plex_version"):
        versions.append(f"Plex Media Server : {ex['plex_version']}")
    if ex.get("jellyfin"):
        j = ex["jellyfin"]
        versions.append(f"{j.get('product') or 'Jellyfin'} : {j.get('version')}")
    if ex.get("shelly"):
        vote("iot", 5, "module Shelly")
        model = model or f"Shelly {ex['shelly'].get('model') or ''}".strip()
        if ex["shelly"].get("version"):
            versions.append(f"Micrologiciel Shelly : {ex['shelly']['version']}")

    mdns = pr.get("mdns") or []
    for svc in mdns:
        label, t = MDNS_SERVICES.get(svc["type"], (None, None))
        use(label)
        vote(t, 4, f"service mDNS {svc['type']}")
        txt = svc.get("txt") or {}
        m = txt.get("md") or txt.get("model") or txt.get("am") or txt.get("rpmd") or txt.get("ty") \
            or txt.get("product")
        if m and not model:
            model = m.strip("()")
        if txt.get("osxvers"):
            os_vote(f"macOS (Darwin {txt['osxvers']})", 5)
        if txt.get("srcvers"):
            versions.append(f"AirPlay : {txt['srcvers']}")
        if txt.get("fn") and txt["fn"] not in [x["name"] for x in names]:
            names.append({"name": txt["fn"], "source": "mDNS (sondage)"})
        if svc.get("instance") and svc["instance"] not in [x["name"] for x in names]:
            names.append({"name": svc["instance"], "source": f"mDNS {svc['type']}"})
    if model and re.search(r"^(iphone|ipad|macbook|imac|mac|appletv|watch)", model, re.I):
        os_vote({"iphone": "iOS", "ipad": "iPadOS", "appletv": "tvOS", "watch": "watchOS"}
                .get(re.match(r"[a-z]+", model.lower()).group(0), "macOS"), 6)
    if nb.get("name"):
        os_vote("Windows (ou partage Samba)", 2)

    # --- Risques visibles
    op = set(pr.get("open_ports") or [])
    if 23 in op:
        risks.append(("ÉLEVÉ", "Telnet ouvert : accès d'administration non chiffré, cible n°1 des botnets."))
    if 21 in op:
        risks.append(("MOYEN", "FTP ouvert : mots de passe transmis en clair."))
    if 5900 in op:
        risks.append(("MOYEN", "VNC ouvert : vérifiez qu'un mot de passe fort est exigé."))
    if 3389 in op:
        risks.append(("INFO", "Bureau à distance actif."))
    if 1883 in op:
        risks.append(("MOYEN", "MQTT sans chiffrement : vérifiez qu'une authentification est exigée."))
    if 554 in op:
        risks.append(("INFO", "Flux vidéo RTSP accessible : vérifiez le mot de passe de la caméra."))
    if 80 in op and not op & TLS_PORTS and any(s.get("title") for s in pr.get("services") or []):
        risks.append(("INFO", "Interface d'administration web sans HTTPS."))
    if is_random_mac(mac):
        risks.append(("INFO", "Adresse MAC privée (aléatoire) : fabricant masqué, l'adresse peut changer "
                              "selon le réseau ou dans le temps."))

    # --- Résultat
    best = max(scores, key=scores.get) if scores else (ht or None)
    sc = scores.get(best, 0)
    conf = "élevée" if sc >= 8 else "moyenne" if sc >= 4 else "faible"
    os_guess = max(os_votes, key=os_votes.get) if os_votes else None

    wifi = None
    if station:
        flags = station.get("flags") or {}
        std = ("Wi-Fi 5 (802.11ac)" if flags.get("vht") else "Wi-Fi 4 (802.11n)" if flags.get("ht")
               else "802.11a/b/g" if flags.get("legacy") else None)
        br = lambda s: (s or {}).get("bitrate")
        wifi = {
            "ap": station.get("_ap"), "signal": _signal_label(station.get("signal")),
            "standard": std,
            "rate_down": f"{br(station.get('last_tx')) / 10:.0f} Mbit/s" if (br(station.get("last_tx")) or -1) > 0 else None,
            "rate_up": f"{br(station.get('last_rx')) / 10:.0f} Mbit/s" if (br(station.get("last_rx")) or -1) > 0 else None,
            "width": (station.get("last_tx") or {}).get("width"),
            "connected_for": station.get("conn_duration"),
        }

    ips = [c.get("addr") for c in host.get("l3connectivities") or [] if c.get("addr")]
    return {
        "mac": mac,
        "name": reg.get("label") or host.get("primary_name") or station.get("hostname") or mac,
        "status": reg.get("status", "unknown"),
        "type": best, "type_label": TYPE_LABEL.get(best, best) if best else "Inconnu",
        "type_confidence": conf if best else None,
        "type_reasons": sorted(set(reasons.get(best, [])))[:4],
        "os": os_guess, "model": model,
        "vendor": vendor or None, "random_mac": is_random_mac(mac),
        "versions": list(dict.fromkeys(versions))[:8],
        "usages": usages[:10], "names": names[:10],
        "services": [{k: v for k, v in s.items() if v not in (None, "", {})} for s in pr.get("services") or []],
        "mdns": [s["type"] for s in mdns],
        "ips": ips, "active": bool(host.get("active") or station),
        "connection": "Wi-Fi" if station else ("Filaire / non déterminé" if host else None),
        "wifi": wifi,
        "first_activity": host.get("first_activity"), "last_activity": host.get("last_activity"),
        "traffic_72h": traffic_totals,
        "risks": [{"sev": s, "text": t} for s, t in risks],
        "probe": {"ts": pr.get("ts"), "ip": pr.get("ip"), "duration": pr.get("duration"),
                  "open_ports": pr.get("open_ports")} if pr else None,
        "note": reg.get("note"),
    }


def short_kind(profile):
    parts = [profile["type_label"] if profile.get("type") else None, profile.get("os"), profile.get("model")]
    seen, out = set(), []
    for p in parts:
        if p and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return " · ".join(out[:2])
