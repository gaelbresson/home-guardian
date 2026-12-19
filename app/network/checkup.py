"""Bilan réseau noté : Internet, Freebox, Wi-Fi, répéteurs, Players, sécurité, appareils, home-guardian.

Reprend le bilan de home-hub et les règles d'audit de freebox-audit (exposition, redirections,
UPnP, FTP, VPN, changements depuis le bilan précédent, envois nocturnes). Chaque constat est
enregistré en code + valeurs (rédigé à l'affichage, voir texts.py). Les clés Wi-Fi ne sont jamais
conservées : seule une empreinte courte sert à détecter un changement.
"""

import asyncio
import hashlib
import json
import logging
import time
from datetime import datetime

from .. import db, events
from ..devices import identify, registry
from ..freebox.client import FreeboxError, host_mac
from . import measure, texts, traffic

log = logging.getLogger("hg.checkup")
SEV_W = {"critical": 20, "warning": 5, "info": 0, "ok": 0}
SECTION_CAP = 25          # une rubrique ne peut pas retirer plus de 25 points : la note reste lisible
ORDER = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
SECTION_ORDER = list(texts.SECTIONS)
MEMBER_SECTIONS = {"internet", "freebox", "wifi", "repeaters", "players"}
SERVER_MODELS = {"fbxgw7": "Delta", "fbxgw8": "Pop", "fbxgw9": "Ultra", "fbxgw6": "Revolution", "fbxgw1": "Revolution"}
SENSITIVE_PORTS = {21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 135: "RPC Windows", 139: "NetBIOS",
                   445: "SMB", 1433: "SQL Server", 1900: "UPnP/SSDP", 2375: "Docker API", 3306: "MySQL",
                   3389: "RDP", 5432: "PostgreSQL", 5900: "VNC", 5985: "WinRM", 6379: "Redis", 8080: "HTTP alt",
                   9200: "Elasticsearch", 27017: "MongoDB"}
NIGHT_UPLOAD_MB = 300


def link_of(h):
    ap = (h or {}).get("access_point") or {}
    w = ap.get("wifi_information") or {}
    rate = lambda v: round(v / 10, 1) if isinstance(v, (int, float)) else None   # unité Freebox : 100 kbit/s
    return {"via": ap.get("type"), "ap_mac": ap.get("mac"), "band": w.get("band"), "standard": w.get("standard"),
            "ssid": w.get("ssid"), "signal": w.get("signal"), "phy_rx": rate(w.get("phy_rx_rate")),
            "phy_tx": rate(w.get("phy_tx_rate")), "session": w.get("sess_duration")}


def ipv4_of(h):
    conns = (h or {}).get("l3connectivities") or []
    return next((c["addr"] for c in conns if c.get("af") == "ipv4" and c.get("active")), None) or \
        next((c["addr"] for c in conns if c.get("af") == "ipv4"), None)


class Checkup:
    """Un seul bilan à la fois ; avancement consultable pendant qu'il tourne."""

    def __init__(self, fb, tuya=None, net=measure.Net):
        self.fb, self.tuya, self.net = fb, tuya, net
        self.state = {"running": False, "progress": 0, "step": None, "error": None}
        self.task = None

    # ------------------------------------------------------------------ lancement
    def start(self, trigger="manual", actor=None):
        if self.state["running"]:
            return False
        self.state = {"running": True, "progress": 0, "step": "start", "error": None, "started": time.time()}
        self.task = asyncio.create_task(self._guarded(trigger, actor))
        return True

    async def _guarded(self, trigger, actor):
        try:
            return await self.run(trigger, actor)
        except Exception as e:
            log.exception("Bilan réseau en échec")
            self.state.update(running=False, error=str(e))

    def _step(self, name, pct):
        self.state.update(step=name, progress=pct)

    # ------------------------------------------------------------------ bilan
    async def run(self, trigger="manual", actor=None):
        F = []

        def add(section, sev, code, fix=None, device=None, **v):
            F.append({"section": section, "sev": sev, "code": code, "v": v, **({"fix": fix} if fix else {}),
                      **({"device": device} if device else {})})

        fb, net = self.fb, self.net
        errors = []

        async def g(path, default=None):
            try:
                r = await fb.get(path)
                return default if r is None and default is not None else r
            except FreeboxError as e:
                errors.append((path, str(e)))
                return default if default is not None else {}

        self._step("measure", 5)
        # mesures lentes en parallèle pendant la lecture de la Freebox
        th = asyncio.to_thread
        box_ip = (fb.base.split("//")[-1].split("/")[0].split(":")[0] if getattr(fb, "base", None) else "192.168.1.254")
        jobs = {
            "gw": th(net.ping, box_ip, 10),
            "p1": th(net.ping, "1.1.1.1", 10, (443, 53)),
            "p8": th(net.ping, "8.8.8.8", 10, (443, 53)),
            "dns": th(lambda: [(n, net.dns(n)) for n in ("www.google.com", "www.free.fr", "cloudflare.com")]),
            "https": th(lambda: [(u, *net.https(u)) for u in ("https://www.google.com/generate_204",
                                                               "https://www.cloudflare.com/cdn-cgi/trace")]),
            "fw": th(net.latest_posts),
        }
        if self.tuya:
            jobs["tuya"] = th(self._tuya_probe)
        futs = {k: asyncio.ensure_future(v) for k, v in jobs.items()}
        self._futs = futs

        self._step("freebox", 15)
        system = await g("/system/")
        conn = await g("/connection/")
        ftth = await g("/connection/ftth/") if conn.get("media") == "ftth" else {}
        logs = await g("/connection/logs/", [])
        ipv6 = await g("/connection/ipv6/config/")
        cconf = await g("/connection/config/")
        dhcp = await g("/dhcp/config/")
        wstate, wcfg, wplan = await g("/wifi/state/"), await g("/wifi/config/"), await g("/wifi/planning/")
        aps, bss = await g("/wifi/ap/", []), await g("/wifi/bss/", [])
        reps = await g("/repeater/", [])
        hosts = await g("/lan/browser/pub/", [])
        redirs = await g("/fw/redir/", [])
        dmz = await g("/fw/dmz/")
        upnp = await g("/upnpigd/config/")
        upnp_redirs = await g("/upnpigd/redir/", [])
        ftp = await g("/ftp/config/")
        vpns = await g("/vpn/", [])
        vpn_users = await g("/vpn/user/", [])
        vpn_conns = await g("/vpn/connection/", [])
        leases = await g("/dhcp/static_lease/", [])
        try:
            players, player_err = await fb.get("/player/") or [], None
        except FreeboxError as e:
            players, player_err = [], str(e)
        lst = lambda x: x if isinstance(x, list) else []
        hosts, aps, bss, reps, redirs, upnp_redirs = map(lst, (hosts, aps, bss, reps, redirs, upnp_redirs))
        names = {d["mac"]: registry.display_name(d) for d in registry.all_devices()}
        hname = lambda h: names.get(host_mac(h)) or h.get("primary_name") or host_mac(h)

        # ================================================================ Internet
        self._step("internet", 30)
        S = "internet"
        if conn.get("state") == "up":
            add(S, "ok", "inet_up", media=(conn.get("media") or "").upper(), type=conn.get("type") or "",
                down=round((conn.get("bandwidth_down") or 0) / 1e9, 2), up=round((conn.get("bandwidth_up") or 0) / 1e6),
                ipv4=conn.get("ipv4") or "?")
        else:
            add(S, "critical", "inet_down", state=conn.get("state") or "?")
        if ftth.get("sfp_has_power_report"):
            rx, tx = ftth.get("sfp_pwr_rx", 0) / 100, ftth.get("sfp_pwr_tx", 0) / 100
            v = dict(rx=round(rx, 1), tx=round(tx, 1), model=ftth.get("sfp_model") or "SFP")
            add(S, *(("critical", "fibre_bad") if rx < -27 or rx > -8 else ("warning", "fibre_low") if rx < -24 else ("ok", "fibre_ok")), **v)
        week = time.time() - 7 * 86400
        logs = lst(logs)
        drops = [x for x in logs if x.get("type") == "link" and x.get("state") == "down" and (x.get("date") or 0) > week]
        ups = [x["date"] for x in logs if x.get("type") == "link" and x.get("state") == "up" and x.get("date")]
        up_dur = time.time() - max(ups) if ups else None
        if drops:
            add(S, "warning" if len(drops) < 3 else "critical", "drops", n=len(drops), up_dur=up_dur)
        elif logs:
            add(S, "ok", "no_drops", up_dur=up_dur)

        gw, p1, p8 = await futs["gw"], await futs["p1"], await futs["p8"]
        if gw.get("received"):
            bad = gw["loss_pct"] >= 10 or gw["avg"] > 30
            add(S, "warning" if bad else "ok", "box_link_weak" if bad else "box_link_ok",
                how="ping" if gw["method"] == "icmp" else f"TCP {gw.get('port')}", avg=gw["avg"], p95=gw["p95"], loss=gw["loss_pct"])
        inet = [x for x in (p1, p8) if x.get("received")]
        if inet:
            best = min(inet, key=lambda x: x["avg"])
            v = dict(cf=p1.get("avg", "–"), gg=p8.get("avg", "–"), loss=min(x["loss_pct"] for x in inet))
            lat_box = gw.get("avg") or 0
            if best["loss_pct"] >= 5:
                add(S, "warning", "inet_loss", **v)
            elif best["avg"] - lat_box > 40:
                add(S, "warning", "inet_latency_high", **v)
            else:
                add(S, "ok", "inet_latency_ok", **v)
        else:
            add(S, "critical", "inet_no_ping")
        dns = await futs["dns"]
        ok_dns = [t for _, t in dns if t is not None]
        servers = [x for x in (dhcp.get("dns") or []) if x] or ["?"]
        if len(ok_dns) == len(dns):
            add(S, "ok" if max(ok_dns) < 300 else "warning", "dns_ok" if max(ok_dns) < 300 else "dns_slow",
                list=[f"{n} {t} ms" for n, t in dns], servers=servers)
        else:
            add(S, "critical", "dns_fail", list=[f"{n} : {'—' if t is None else str(t) + ' ms'}" for n, t in dns])
        hs = await futs["https"]
        if all(isinstance(c, int) and c < 400 for _, _, c in hs):
            add(S, "ok", "https_ok", list=[f"{u.split('/')[2]} {t} ms" for u, t, _ in hs])
        else:
            add(S, "critical", "https_fail", list=[f"{u.split('/')[2]} : {c}" for u, _, c in hs])
        if ipv6.get("ipv6_enabled") and conn.get("ipv6"):
            add(S, "ok", "ipv6_on", addr=conn["ipv6"])
        elif ipv6:
            add(S, "info", "ipv6_off")

        self._step("speed", 45)
        mbps = await th(net.download)
        line = round((conn.get("bandwidth_down") or 0) / 1e6)
        me = measure.host_ip()
        my_link = link_of(next((h for h in hosts if ipv4_of(h) == me), None)) if me else None
        if mbps is None:
            add(S, "warning", "speed_fail")
        else:
            via = {"code": "via_wifi", "v": {"via": my_link["via"], "signal": my_link["signal"], "phy": my_link["phy_rx"]}} \
                if my_link and my_link.get("band") else ""
            v = dict(mbps=mbps, line=line, via=via)
            if line and mbps < line * 0.05 and via:
                add(S, "info", "speed_wifi_limited", **v)
            elif line and mbps < line * 0.05:
                add(S, "warning", "speed_low", **v)
            else:
                add(S, "ok", "speed_ok", **v)

        # ================================================================ Freebox Server
        self._step("box", 60)
        S = "freebox"
        posts = await futs["fw"] or []
        model = SERVER_MODELS.get((system.get("board_name") or "")[:6], "")
        firmware = []
        cur = system.get("firmware_version")
        self._fw(add, firmware, S, f"Freebox Server {model}".strip(), cur, measure.latest_for(posts, "server", model),
                 "adv_server", "reboot:server")
        temps = [s for s in system.get("sensors") or [] if isinstance(s.get("value"), (int, float))]
        if temps:
            hot = [s for s in temps if s["value"] >= (95 if "cpu" in (s.get("id") or "").lower() else 65)]
            desc = [f"{s.get('name')} {s['value']} °C" for s in temps]
            if hot:
                add(S, "warning", "temp_hot", hot=[s.get("name") for s in hot], list=desc)
            else:
                add(S, "ok", "temp_ok", list=desc)
        fans = system.get("fans") or []
        if fans and any((f.get("value") or 0) == 0 for f in fans):
            add(S, "warning", "fan_stopped", list=[f"{f.get('name')} {f.get('value')} tr/min" for f in fans])
        if system.get("uptime_val"):
            add(S, "info", "uptime", up_dur=system["uptime_val"])
        if system.get("disk_status") not in (None, "active", "sleeping", "not_detected"):
            add(S, "warning", "disk_issue", state=system["disk_status"])

        # ================================================================ Wi-Fi
        S = "wifi"
        if wcfg.get("enabled") is False:
            add(S, "critical", "wifi_off")
        missing = [p.get("band") for p in wstate.get("expected_phys") or [] if not p.get("detected")]
        if missing:
            add(S, "critical", "radio_missing", list=missing)
        for a in aps:
            st, band = a.get("status") or {}, (a.get("config") or {}).get("band")
            if st.get("state") != "active":
                ps = "power_saving" in str(st.get("state"))
                add(S, "info", "radio_off", fix="wifi_power_saving_off" if ps else None, band=band, name=a.get("name"),
                    state=st.get("state"), advice={"code": "adv_radio_ps"} if ps else "")
                continue
            ch = st.get("primary_channel")
            usage = lst(await g(f"/wifi/ap/{a['id']}/channel_usage/", []))
            here = next((u for u in usage if u.get("channel") == ch), {})
            busy = here.get("rx_busy_percent")
            best = min(usage, key=lambda u: u.get("rx_busy_percent", 100)) if usage else None
            n = sum((b.get("status") or {}).get("sta_count", 0) for b in bss if b.get("phy_id") == a["id"])
            v = dict(band=band, name=a.get("name"), ch=ch, width=st.get("channel_width"), busy="?" if busy is None else busy, n=n)
            if busy is not None and busy >= 50:
                cands = [u for u in usage if u.get("channel") in (1, 6, 11) and u.get("channel") != ch] if band == "2d4g" else []
                better = min(cands, key=lambda u: u.get("rx_busy_percent", 100)) if cands else None
                fix = f"wifi_channel:{a['id']}:{better['channel']}" if better and better.get("rx_busy_percent", 100) < busy - 15 else None
                add(S, "warning", "radio_busy", fix=fix, best=best and best["channel"], best_busy=best and best.get("rx_busy_percent"), **v)
            else:
                add(S, "ok", "radio_ok", **v)
        if wcfg.get("power_saving"):
            add(S, "info", "power_saving_on", fix="wifi_power_saving_off")
        elif wcfg.get("enabled"):
            add(S, "info", "power_saving_off", fix="wifi_power_saving_on")
        if wplan.get("use_planning"):
            add(S, "info", "planning_on", fix="wifi_planning_off")
        clients = []
        for h in hosts:
            lk = link_of(h)
            if h.get("active") and lk["signal"] is not None:
                clients.append((lk["signal"], hname(h), lk["via"], lk["standard"], host_mac(h)))
        clients.sort()
        weak = [c for c in clients if c[0] <= -78]
        fair = [c for c in clients if -78 < c[0] <= -70]
        if weak:
            add(S, "warning", "weak_clients", n=len(weak), list=[f"{nm} {s} dBm ({via})" for s, nm, via, *_ in weak])
        if fair:
            add(S, "info", "fair_clients", n=len(fair), list=[f"{nm} {s} dBm" for s, nm, *_ in fair])
        if clients and not weak:
            add(S, "ok", "clients_ok", n=len(clients), weakest=clients[0][0])
        legacy = [c for c in clients if c[3] in ("a", "b", "g")]
        if legacy:
            add(S, "info", "legacy_clients", n=len(legacy), list=[c[1] for c in legacy[:8]])

        # ================================================================ répéteurs
        self._step("repeaters", 72)
        S = "repeaters"
        if not reps:
            add(S, "info", "no_repeater")
        rep_ref = measure.latest_for(posts, "repeater")
        for r in reps:
            nm = r.get("name") or "Repeater"
            if r.get("status") != "running" or r.get("connection") != "connected":
                add(S, "critical", "rep_down", name=nm, status=r.get("status"), conn=r.get("connection"))
                continue
            self._fw(add, firmware, S, f"{nm}", r.get("firmware_version"), rep_ref, "adv_repeater", f"reboot:repeater:{r['id']}")
            bh = next((b for b in r.get("backhaul") or [] if b.get("best")), {})
            lk = {"code": "rep_link", "v": {"type": bh.get("type"), "band": bh.get("band"), "signal": bh.get("signal"),
                                             "placement": bh.get("placement_str"), "mbps": round((bh.get("throughput") or 0) / 1000)}}
            if bh.get("type") == "eth":
                add(S, "ok", "rep_wired", name=nm)
            elif bh.get("placement_str") == "weak":
                add(S, "critical", "rep_far", name=nm, link=lk)
            elif bh.get("too_close") or (r.get("advice") or {}).get("too_close"):
                add(S, "warning", "rep_close", name=nm, link=lk)
            else:
                add(S, "ok", "rep_ok", name=nm, placement=bh.get("placement_str"), link=lk)
            if r.get("boot_time"):
                add(S, "info", "rep_clients", name=nm, n=len([c for c in clients if c[2] == "repeater"]),
                    up_dur=time.time() - r["boot_time"], ip=(r.get("ip") or {}).get("v4"))

        # ================================================================ Players
        S = "players"
        lan_players = [h for h in hosts if "freebox player" in " ".join(n.get("name", "") for n in h.get("names") or []).lower()]
        if any(h.get("active") for h in lan_players):
            lan_players = [h for h in lan_players if h.get("active")]
        for h in lan_players:
            add(S, "ok" if h.get("active") else "warning", "player_on" if h.get("active") else "player_absent",
                name=h.get("primary_name") or "Freebox Player", ip=ipv4_of(h) or "")
        if player_err and lan_players:
            add(S, "info", "player_no_perm")
        for p in lst(players):
            raw = (p.get("device_model") or "").lower()
            pmodel = "Delta" if "7" in raw or "delta" in raw else "Mini" if "mini" in raw else "Pop" if "pop" in raw or "8" in raw else "Revolution"
            nm = p.get("device_name") or "Freebox Player"
            if not p.get("reachable"):
                add(S, "warning", "player_unreachable", name=nm)
                continue
            v = None
            for path in (f"/player/{p['id']}/api/v6/system/", f"/player/{p['id']}/api/v6/status/"):
                try:
                    info = await fb.get(path) or {}
                    v = info.get("firmware_version") or info.get("fw_version")
                    if v:
                        break
                except FreeboxError:
                    pass
            self._fw(add, firmware, S, nm, v, measure.latest_for(posts, "player", pmodel), "adv_player", f"reboot:player:{p['id']}")

        # ================================================================ sécurité
        self._step("security", 82)
        S = "security"
        weak_wifi = False
        for b in bss:
            c = b.get("config") or {}
            if not c.get("enabled", True):
                continue
            enc, ssid = (c.get("encryption") or "").lower(), c.get("ssid") or b.get("id")
            if enc in ("none", "wep", "") or ("tkip" in enc and "ccmp" not in enc) or enc == "wpa_psk_auto":
                add(S, "critical" if enc in ("none", "wep", "") else "warning", "wifi_weak_enc", ssid=ssid, enc=enc or "none")
                weak_wifi = True
            if c.get("wps_enabled"):
                add(S, "warning", "wps_on", fix=f"wps_off:{b.get('id')}", ssid=ssid)
            klen = len(c.get("key") or "")
            if klen and klen < 12:
                add(S, "warning", "wifi_key_short", ssid=ssid, len=klen)
        encs = sorted({(b.get("config") or {}).get("encryption") for b in bss if (b.get("config") or {}).get("enabled", True)} - {None})
        if encs and not weak_wifi:
            add(S, "ok", "wifi_enc_ok", list=encs)
        if ipv6.get("ipv6_enabled") and not ipv6.get("ipv6_firewall"):
            add(S, "warning", "ipv6_fw_off", fix="ipv6_firewall_on")
        elif ipv6.get("ipv6_enabled"):
            add(S, "ok", "ipv6_fw_on")
        if cconf.get("remote_access"):
            add(S, "info" if cconf.get("is_secure_pass") else "critical",
                "remote_access" if cconf.get("is_secure_pass") else "remote_access_weak",
                fix="remote_access_off", port=cconf.get("remote_access_port"))
        if cconf.get("api_remote_access"):
            add(S, "warning", "api_remote", fix="api_remote_off")
        if cconf.get("ping"):
            add(S, "info", "ping_wan")
        if cconf.get("wol"):
            add(S, "info", "wol_wan")
        if cconf.get("allow_token_request"):
            add(S, "warning", "token_request", fix="token_request_off")
        if dmz.get("enabled"):
            add(S, "critical", "dmz", ip=dmz.get("ip"))
        for r in redirs:
            if not r.get("enabled"):
                continue
            a = int(r.get("wan_port_start") or 0)
            b = int(r.get("wan_port_end") or a)
            label = f"{(r.get('ip_proto') or '?').upper()} {a}{'-' + str(b) if b != a else ''} → {r.get('lan_ip')}:{r.get('lan_port')}"
            hit = [f"{p} ({n})" for p, n in SENSITIVE_PORTS.items() if a <= p <= b]
            v = dict(label=label, src=r.get("src_ip") or "0.0.0.0", comment=r.get("comment") or "")
            if hit:
                add(S, "warning", "redir_sensitive", services=hit, **v)
            else:
                add(S, "info", "redir", **v)
            if b - a > 100:
                add(S, "warning", "redir_wide", label=label)
        if upnp.get("enabled"):
            add(S, "info", "upnp_on", fix="upnp_off")
        elif "enabled" in upnp:
            add(S, "ok", "upnp_off")
        for r in upnp_redirs:
            port = r.get("ext_port")
            add(S, "critical" if port in SENSITIVE_PORTS else "warning", "upnp_redir",
                proto=r.get("proto", "?"), port=port, ip=r.get("int_ip"), iport=r.get("int_port"), desc=r.get("desc", ""))
        if ftp.get("enabled"):
            if ftp.get("allow_remote_access"):
                add(S, "warning", "ftp_remote")
            if ftp.get("allow_anonymous"):
                add(S, "critical" if ftp.get("allow_anonymous_write") else "warning", "ftp_anon",
                    write=" (écriture)" if ftp.get("allow_anonymous_write") else "")
            elif not ftp.get("allow_remote_access"):
                add(S, "info", "ftp_local")
        for v in lst(vpns):
            if (v.get("state") or "") not in ("", "stopped"):
                add(S, "info", "vpn_server", name=v.get("name"))
        for c in lst(vpn_conns):
            add(S, "warning", "vpn_conn", user=c.get("user"), src=c.get("src_ip"), vpn=c.get("vpn"), ip=c.get("local_ip"))
        snapshot = self._snapshot(redirs, upnp_redirs, vpn_users, cconf, dmz, upnp, ftp, bss)
        prev = db.one("SELECT snapshot FROM checkups WHERE snapshot IS NOT NULL ORDER BY id DESC LIMIT 1")
        if prev:
            self._diff(add, snapshot, json.loads(prev["snapshot"]))
        limit = int(db.get_setting("night_upload_mb", NIGHT_UPLOAD_MB))
        for mac, total in traffic.night_uploads().items():
            if total >= limit * 1048576:
                d = registry.get(mac) or {}
                big = total >= 5 * limit * 1048576
                add(S, "critical" if big or d.get("trust") != "known" else "warning", "night_upload", device=mac,
                    name=names.get(mac, mac), mb=round(total / 1048576), limit=limit)

        # ================================================================ appareils
        S = "devices"
        active = [d for d in registry.all_devices() if d["active"]]
        for d in active:
            if d["trust"] == "blocked":
                add(S, "critical", "dev_blocked_online", device=d["mac"], name=names[d["mac"]],
                    ip=identify.first_ipv4(d["ips"]) or "?", link="Wi-Fi" if d.get("station") else "?")
        unknown = [d for d in active if d["trust"] == "unknown"]
        if unknown:
            recent = any(time.time() - (d.get("first_seen") or 0) < 7 * 86400 for d in unknown)
            add(S, "warning" if recent else "info", "dev_unknown", n=len(unknown),
                list=[f"{names[d['mac']]} ({identify.first_ipv4(d['ips']) or d['mac']})" for d in unknown[:15]])
        elif active:
            add(S, "ok", "dev_all_known", n=len(active))

        # ================================================================ home-guardian
        self._step("guardian", 92)
        S = "guardian"
        perms = getattr(fb, "permissions", {}) or {}
        miss = [k for k in ("settings", "parental", "profile", "player") if not perms.get(k)]
        add(S, "ok" if not miss else "info", "perms", granted=[k for k, v in perms.items() if v],
            missing={"code": "perms_missing", "v": {"list": miss}} if miss else "",
            advice={"code": "perms_missing", "part": 2} if miss else "")
        await self._guardian_checks(add, S, leases, names)

        # ================================================================ fin
        for p, e in errors:
            log.info("Bilan : %s indisponible (%s)", p, e)
        F.sort(key=lambda f: (SECTION_ORDER.index(f["section"]), ORDER[f["sev"]]))
        score = score_of(F)
        kpis = {"download_mbps": mbps, "line_mbps": line,
                "ping_internet": min((x["avg"] for x in inet), default=None), "ping_box": gw.get("avg"),
                "wifi_devices": len(clients), "weak_devices": len(weak), "unknown_devices": len(unknown),
                "server_fw": cur, "repeaters": len(reps), "firmware": firmware,
                "by_section": {s: {k: sum(1 for f in F if f["section"] == s and f["sev"] == k) for k in ORDER} for s in SECTION_ORDER}}
        last = db.one("SELECT score, findings FROM checkups ORDER BY id DESC LIMIT 1")
        cid = db.run("INSERT INTO checkups(ts, trigger, actor, score, findings, kpis, snapshot) VALUES(?,?,?,?,?,?,?)",
                     (db.now(), trigger, actor, score, json.dumps(F), json.dumps(kpis), json.dumps(snapshot)))
        db.run("DELETE FROM checkups WHERE id NOT IN (SELECT id FROM checkups ORDER BY id DESC LIMIT 200)")
        self._announce(cid, score, F, last)
        self.state.update(running=False, progress=100, step="done", last_id=cid)
        return cid

    # ------------------------------------------------------------------ détails
    @staticmethod
    def _fw(add, firmware, section, name, cur, ref, advice, target):
        item = {"name": name, "current": cur, "latest": ref and ref["version"], "target": target, "status": "unknown"}
        firmware.append(item)
        if not cur:
            add(section, "info", "fw_unknown", name=name)
            return
        if not ref:
            item["status"] = "noref"
            add(section, "info", "fw_noref", name=name, cur=cur)
            return
        pub = time.time() - ref["date"] if ref.get("date") else 0
        v = dict(name=name, cur=cur, latest=ref["version"], pub_dur=pub, advice={"code": advice})
        if measure.ver(cur) >= measure.ver(ref["version"]):
            item["status"] = "ok"
            add(section, "ok", "fw_ok", **v)
        elif ref.get("date") and pub < 7 * 86400:
            item["status"] = "rolling"
            add(section, "info", "fw_rolling", fix=target, **v)
        else:
            item["status"] = "old"
            add(section, "warning", "fw_old", fix=target, **v)

    def _tuya_probe(self):
        from ..home import tuya_store
        res = []
        for d in tuya_store.all_devices():
            if d["key_enc"] and d["ip"]:
                st = self.tuya._status_sync(d["id"], retries=1) if not (self.tuya.watch_status(d["id"]) or {}).get("status") == "watching" else {"dps": {}}
                res.append((tuya_store.display_name(d), bool(st and "dps" in st), d["mac"]))
        return res

    async def _guardian_checks(self, add, S, leases, names):
        if self.tuya:
            from ..home import ha, tuya_store
            devs = [d for d in tuya_store.all_devices() if d["key_enc"] and d["mac"]]
            if devs:
                lease_macs = {(x.get("mac") or "").lower() for x in leases} if isinstance(leases, list) else set()
                nolease = sorted(tuya_store.display_name(d) for d in devs if d["mac"] not in lease_macs)
                if nolease:
                    add(S, "warning", "tuya_no_lease", n=len(nolease), list=nolease)
                else:
                    add(S, "ok", "tuya_lease_ok", n=len(devs))
            res = await self.state_future("tuya")
            if res:
                bad = [n for n, ok, _ in res if not ok]
                if bad:
                    add(S, "warning" if len(bad) < len(res) else "critical", "tuya_unreachable", bad=len(bad), n=len(res), list=bad)
                else:
                    add(S, "ok", "tuya_ok", n=len(res))
                try:
                    b = await self.tuya.cloud_state(self.fb)
                    if b["total"]:
                        if b["blocked"] and b["covered"] >= b["total"]:
                            add(S, "ok", "tuya_cloud_ok", covered=b["covered"], total=b["total"])
                        elif b["blocked"]:
                            add(S, "warning", "tuya_cloud_partial", covered=b["covered"], total=b["total"])
                        else:
                            add(S, "warning", "tuya_cloud_open", fix="tuya_block_on", total=b["total"])
                except Exception as e:
                    add(S, "info", "check_error", what="Tuya cloud", msg=str(e)[:120])
            if ha.config()["configured"]:
                try:
                    add(S, "ok", "ha_ok", msg=await ha.test())
                except Exception as e:
                    add(S, "warning", "ha_err", msg=str(e)[:160])

    async def state_future(self, key):
        """Résultat d'une mesure lancée au début (les objets Tuya sont sondés en parallèle)."""
        return await self._futs[key] if key in getattr(self, "_futs", {}) else None

    @staticmethod
    def _snapshot(redirs, upnp_redirs, vpn_users, cconf, dmz, upnp, ftp, bss):
        pick = lambda d, keys: {k: d.get(k) for k in keys if isinstance(d, dict) and k in d}
        return {
            "redirs": sorted(f"{r.get('ip_proto')}:{r.get('wan_port_start')}-{r.get('wan_port_end')}->{r.get('lan_ip')}:{r.get('lan_port')}"
                             for r in redirs if r.get("enabled")),
            "upnp": {f"{r.get('proto')}:{r.get('ext_port')}->{r.get('int_ip')}": r.get("desc", "") for r in upnp_redirs},
            "vpn_users": sorted(u.get("login") for u in vpn_users if isinstance(u, dict) and u.get("login")) if isinstance(vpn_users, list) else [],
            "settings": {**{f"connection.{k}": v for k, v in pick(cconf, ("remote_access", "remote_access_port", "api_remote_access", "ping", "allow_token_request")).items()},
                         **{f"dmz.{k}": v for k, v in pick(dmz, ("enabled", "ip")).items()},
                         **{f"upnp.{k}": v for k, v in pick(upnp, ("enabled",)).items()},
                         **{f"ftp.{k}": v for k, v in pick(ftp, ("enabled", "allow_anonymous", "allow_remote_access")).items()}},
            "wifi": {str(b.get("id")): {"ssid": (b.get("config") or {}).get("ssid"),
                                        "encryption": (b.get("config") or {}).get("encryption"),
                                        "wps_enabled": (b.get("config") or {}).get("wps_enabled"),
                                        "key": hashlib.sha256(((b.get("config") or {}).get("key") or "").encode()).hexdigest()[:12]}
                     for b in bss},
        }

    @staticmethod
    def _diff(add, s, p):
        S = "security"
        for k in sorted(set(s["redirs"]) - set(p.get("redirs", []))):
            add(S, "warning", "new_redir", key=k)
        for k in sorted(set(s["upnp"]) - set(p.get("upnp", {}))):
            add(S, "warning", "new_upnp", key=k, desc=s["upnp"][k])
        for login in sorted(set(s["vpn_users"]) - set(p.get("vpn_users", []))):
            add(S, "critical", "new_vpn_user", login=login)
        for k, v in s["settings"].items():
            if k in p.get("settings", {}) and p["settings"][k] != v:
                add(S, "warning", "setting_changed", key=k, old=str(p["settings"][k]), new=str(v))
        for bid, cfg in s["wifi"].items():
            old = p.get("wifi", {}).get(bid)
            if not old:
                continue
            for k in ("ssid", "encryption", "key", "wps_enabled"):
                if old.get(k) != cfg.get(k):
                    add(S, "warning", "wifi_changed", ssid=cfg.get("ssid"), field=k,
                        change="••••" if k == "key" else f"{old.get(k)} → {cfg.get(k)}")

    @staticmethod
    def _announce(cid, score, F, last):
        crit = [f for f in F if f["sev"] == "critical"]
        prev_score = last["score"] if last else None
        new_crit = crit
        if last:
            before = {(f["code"], json.dumps(f["v"], sort_keys=True)) for f in json.loads(last["findings"])}
            new_crit = [f for f in crit if (f["code"], json.dumps(f["v"], sort_keys=True)) not in before]
        sev = "warning" if new_crit or (prev_score is not None and score <= prev_score - 10) else "notice"
        data = {"id": cid, "score": score, "prev": prev_score, "critical": len(crit),
                "new_critical": [{"fr": texts.render(f, "fr")["title"], "en": texts.render(f, "en")["title"]} for f in new_crit[:5]]}
        events.publish("network.checkup", data, sev)
        if new_crit or (prev_score is not None and score <= prev_score - 10):
            events.publish("network.alert", data, "warning")      # déclencheur des règles « bilan »


def score_of(F):
    pen = {}
    for f in F:
        pen[f["section"]] = pen.get(f["section"], 0) + SEV_W[f["sev"]]
    crit = any(f["sev"] == "critical" for f in F)
    s = 100 - sum(min(SECTION_CAP, p) for p in pen.values())
    return max(0, min(s, 79 if crit else 100))        # un point critique empêche une note « verte »


# ==========================================================================
# Lecture des bilans enregistrés
# ==========================================================================
def get(cid=None):
    r = db.one("SELECT * FROM checkups WHERE id=?", (cid,)) if cid else db.one("SELECT * FROM checkups ORDER BY id DESC LIMIT 1")
    if not r:
        return None
    r["findings"], r["kpis"] = json.loads(r["findings"]), json.loads(r["kpis"])
    r.pop("snapshot", None)
    return r


def view(r, lang, admin):
    if not r:
        return None
    F = [texts.render(f, lang) for f in r["findings"] if admin or f["section"] in MEMBER_SECTIONS]
    if not admin:
        for f in F:
            f.pop("fix", None)
    k = dict(r["kpis"])
    if not admin:
        k.pop("unknown_devices", None)
    sections = [{"id": s, "name": texts.SECTIONS[s]["en" if lang == "en" else "fr"],
                 "counts": k.get("by_section", {}).get(s, {})} for s in SECTION_ORDER if admin or s in MEMBER_SECTIONS]
    return {"id": r["id"], "ts": r["ts"], "trigger": r["trigger"], "actor": r["actor"] if admin else None,
            "score": r["score"], "kpis": k, "findings": F, "sections": [s for s in sections if any(f["section"] == s["id"] for f in F)]}


def history(limit=60):
    return db.q("SELECT id, ts, score, trigger FROM checkups ORDER BY id DESC LIMIT ?", (limit,))[::-1]


# ==========================================================================
# Planification
# ==========================================================================
def schedule():
    s = db.get_setting("checkup_schedule") or {}
    return {"enabled": s.get("enabled", True), "hour": int(s.get("hour", 4))}


async def scheduler(ck: Checkup):
    """Bilan automatique quotidien à l'heure choisie (si la Freebox est connectée)."""
    await asyncio.sleep(60)
    while True:
        try:
            sc = schedule()
            now = datetime.now()
            last = db.one("SELECT ts FROM checkups WHERE trigger='auto' ORDER BY id DESC LIMIT 1")
            done_today = last and datetime.fromtimestamp(last["ts"]).date() == now.date()
            if sc["enabled"] and now.hour == sc["hour"] and not done_today and ck.fb.state == "connected":
                ck.start("auto")
        except Exception:
            log.exception("Planification du bilan")
        await asyncio.sleep(300)
