"""Test Wi-Fi d'un appareil (~25 s), repris de home-hub.

En parallèle : relevés du lien par la Freebox (signal, débits, reconnexions, changement de point
d'accès), ping (ICMP sinon TCP) depuis home-guardian vers l'appareil et vers le répéteur qui le
dessert (référence : distingue le lien de l'appareil de celui du PC), environnement radio.
"""

import asyncio
import json
import statistics
import time

from .. import db, events
from ..devices import registry
from ..freebox.client import FreeboxError
from . import measure, texts
from .checkup import ipv4_of, link_of

PING_COUNT = 20
SAMPLE_EVERY = 2.5
W = {"critical": 22, "warning": 8, "info": 0, "ok": 0}

texts.T.update({
    "wt_signal_crit": {"fr": ("Signal Wi-Fi très faible", "moyenne {avg} dBm (min {lo}, max {hi})", "Rapprochez l'appareil ou le répéteur (chaque mur coûte 5 à 10 dB). Sous −80 dBm, des paquets se perdent régulièrement."),
                       "en": ("Very weak Wi-Fi signal", "average {avg} dBm (min {lo}, max {hi})", "Move the device or the repeater closer (each wall costs 5-10 dB). Below −80 dBm packets are regularly lost.")},
    "wt_signal_warn": {"fr": ("Signal Wi-Fi faible", "moyenne {avg} dBm (min {lo}, max {hi})", "Utilisable, mais sensible aux perturbations. Visez −67 dBm ou mieux."),
                       "en": ("Weak Wi-Fi signal", "average {avg} dBm (min {lo}, max {hi})", "Usable, but sensitive to interference. Aim for −67 dBm or better.")},
    "wt_signal_ok": {"fr": ("Bon signal", "moyenne {avg} dBm (min {lo}, max {hi})", ""),
                     "en": ("Good signal", "average {avg} dBm (min {lo}, max {hi})", "")},
    "wt_unstable": {"fr": ("Signal instable", "variation de {delta} dB pendant le test", "Quelque chose bouge entre l'appareil et le point d'accès (portes, personnes) ou l'appareil est en limite de couverture."),
                    "en": ("Unstable signal", "varied by {delta} dB during the test", "Something moves between the device and the access point (doors, people) or the device is at the edge of coverage.")},
    "wt_roaming": {"fr": ("Déconnexions ou changements de point d'accès", "{resets} reconnexion(s), vu sur {aps} point(s) d'accès", "L'appareil hésite entre la box et le répéteur. Améliorer son signal vers l'un des deux arrête ces bascules."),
                   "en": ("Disconnections / roaming during the test", "{resets} reconnection(s), seen on {aps} access point(s)", "The device hesitates between the box and the repeater. Improving its signal to one of them stops the flapping.")},
    "wt_recent": {"fr": ("Reconnecté récemment", "connecté depuis seulement {s} s", "Relancez le test plus tard pour voir s'il décroche à nouveau."),
                  "en": ("Recently reconnected", "connected for only {s} s", "Re-run later to see if it drops again.")},
    "wt_low_rate": {"fr": ("Débit radio faible", "débit négocié {rx} / {tx} Mbit/s (réception / émission)", "La radio est revenue à une modulation lente à cause d'un signal faible ou de perturbations."),
                    "en": ("Low link rate", "negotiated rate {rx} / {tx} Mbit/s (rx/tx)", "The radio fell back to slow modulation because of poor signal or interference.")},
    "wt_legacy": {"fr": ("Wi-Fi ancien (802.11{std})", "les appareils anciens occupent bien plus l'antenne et ralentissent les autres", "Courant pour les puces domotiques bon marché. Gardez-les près du point d'accès."),
                  "en": ("Legacy Wi-Fi standard (802.11{std})", "old devices take much more airtime and slow down every other device on the band", "Normal for some cheap IoT chips. Keeping them close to the access point limits the impact.")},
    "wt_loss_crit": {"fr": ("Pertes de paquets", "{m}", "Les paquets perdus provoquent les lenteurs, coupures et messages « appareil hors ligne »."),
                     "en": ("Packet loss", "{m}", "Lost packets cause the lags, timeouts and 'device offline' messages.")},
    "wt_loss_warn": {"fr": ("Pertes de paquets occasionnelles", "{m}", ""),
                     "en": ("Occasional packet loss", "{m}", "")},
    "wt_latency_crit": {"fr": ("Latence élevée", "{m}", "Typique d'un canal encombré ou d'un appareil en économie d'énergie."),
                        "en": ("High latency", "{m}", "Typical of a congested channel or a device in power-saving mode.")},
    "wt_latency_warn": {"fr": ("Latence ou gigue élevée", "{m}", "Les objets connectés dorment souvent entre deux paquets, mais c'est au-dessus de la normale."),
                        "en": ("Elevated latency / jitter", "{m}", "IoT devices often sleep between packets, adding latency, but this is above normal.")},
    "wt_responsive": {"fr": ("Répond bien", "{m}", ""),
                      "en": ("Responsive", "{m}", "")},
    "wt_measure": {"fr": ("{how} : moyenne {avg} ms, p95 {p95} ms, gigue {jitter} ms, pertes {loss} %", "", ""),
                   "en": ("{how}: avg {avg} ms, p95 {p95} ms, jitter {jitter} ms, loss {loss}%", "", "")},
    "wt_no_answer": {"fr": ("L'appareil ne répond pas", "aucune réponse au ping ni aux ports TCP courants", "Il bloque peut-être le ping ; s'il dysfonctionne aussi dans son application, il est injoignable."),
                     "en": ("Device did not answer", "no reply to ping nor to common TCP ports", "It may block ping; if it also misbehaves in its app, it is effectively unreachable.")},
    "wt_tester_weak": {"fr": ("Le lien de home-guardian lui-même est faible", "référence ({ref}) : moyenne {avg} ms, pertes {loss} %. Les résultats ci-dessus incluent ce trajet.", "Pour des mesures nettes, reliez le PC de home-guardian par câble."),
                       "en": ("home-guardian's own link is weak", "baseline ({ref}): avg {avg} ms, loss {loss}%. Results above include this hop.", "For clean measurements, wire the home-guardian PC.")},
    "wt_device_side": {"fr": ("Le problème vient de l'appareil", "référence ({ref}) : moyenne {avg} ms, pertes {loss} % — le point d'accès répond bien, la dégradation vient du lien radio de l'appareil.", ""),
                       "en": ("Problem is on the device's side", "baseline ({ref}): avg {avg} ms, loss {loss}% — the access point answers well, the degradation comes from the device's radio link.", "")},
    "wt_rep_far": {"fr": ("Répéteur trop loin de la Freebox", "{band} à {signal} dBm, placement « {placement} », ~{mbps} Mbit/s", "Tout ce qui passe par le répéteur est limité par ce lien. Placez-le à mi-chemin."),
                   "en": ("Repeater is too far from the Freebox", "{band} at {signal} dBm, placement “{placement}”, ~{mbps} Mbit/s", "Everything on the repeater is limited by this link. Move it halfway between the box and the devices.")},
    "wt_rep_fair": {"fr": ("Lien répéteur ↔ box correct sans plus", "{band} à {signal} dBm, placement « {placement} », ~{mbps} Mbit/s", ""),
                    "en": ("Repeater ↔ box link is correct but not great", "{band} at {signal} dBm, placement “{placement}”, ~{mbps} Mbit/s", "")},
    "wt_rep_ok": {"fr": ("Bon lien répéteur ↔ box", "{band} à {signal} dBm, placement « {placement} », ~{mbps} Mbit/s", ""),
                  "en": ("Repeater ↔ box link is good", "{band} at {signal} dBm, placement “{placement}”, ~{mbps} Mbit/s", "")},
    "wt_channel_crit": {"fr": ("Canal Wi-Fi encombré", "canal {ch} : occupé à {busy} %, {neigh} réseau(x) voisin(s), {same} sur le même canal", "Changez de canal dans Freebox OS › Paramètres › Wi-Fi. Le moins occupé en ce moment : {best}."),
                        "en": ("Congested Wi-Fi channel", "channel {ch}: {busy}% busy, {neigh} neighbour network(s), {same} on the same channel", "Change the channel in Freebox OS › Settings › Wi-Fi. Least busy now: {best}.")},
    "wt_channel_warn": {"fr": ("Canal Wi-Fi chargé", "canal {ch} : occupé à {busy} %, {neigh} réseau(x) voisin(s), {same} sur le même canal", ""),
                        "en": ("Busy Wi-Fi channel", "channel {ch}: {busy}% busy, {neigh} neighbour network(s), {same} on the same channel", "")},
    "wt_channel_ok": {"fr": ("Canal peu encombré", "canal {ch} : occupé à {busy} %, {neigh} réseau(x) voisin(s), {same} sur le même canal", ""),
                      "en": ("Channel not congested", "channel {ch}: {busy}% busy, {neigh} neighbour network(s), {same} on the same channel", "")},
    "wt_power_saving": {"fr": ("Économie d'énergie Wi-Fi activée sur la Freebox", "la box peut éteindre des radios par moments", "Si les problèmes arrivent à heures fixes, vérifiez la planification Wi-Fi."),
                        "en": ("Wi-Fi power saving is on", "the box may turn some radios off at times", "If problems happen at specific hours, check the Wi-Fi planning.")},
})


class WifiTester:
    def __init__(self, fb, net=measure.Net):
        self.fb, self.net = fb, net
        self.jobs: dict[str, dict] = {}

    def start(self, mac, actor=None):
        j = self.jobs.get(mac)
        if j and j["state"] == "running":
            return False
        self.jobs[mac] = {"state": "running", "progress": 0, "started": time.time()}
        asyncio.create_task(self._run(mac, actor))
        return True

    async def _run(self, mac, actor):
        job = self.jobs[mac]
        try:
            res = await self.measure(mac, job)
            res["findings"], res["score"] = analyse(res)
            tid = db.run("INSERT INTO wifi_tests(mac, ts, score, result) VALUES(?,?,?,?)",
                         (mac, db.now(), res["score"], json.dumps(res)))
            db.run("DELETE FROM wifi_tests WHERE mac=? AND id NOT IN (SELECT id FROM wifi_tests WHERE mac=? ORDER BY id DESC LIMIT 20)", (mac, mac))
            d = registry.get(mac)
            events.publish("network.wifi_test", {"name": registry.display_name(d) if d else mac, "score": res["score"], "by": actor},
                           "info" if res["score"] >= 60 else "warning", device=mac)
            job.update(state="done", progress=100, id=tid)
        except LookupError as e:
            job.update(state="error", error=str(e))
        except Exception as e:
            job.update(state="error", error="failed", message=str(e)[:200])

    async def measure(self, mac, job):
        fb, net = self.fb, self.net
        path = "/lan/browser/pub/ether-" + mac.lower()
        try:
            h = await fb.get(path) or {}
        except FreeboxError:
            raise LookupError("device_offline")
        ip = ipv4_of(h)
        if not h.get("active") or not ip:
            raise LookupError("device_offline")
        lk0 = link_of(h)
        if not lk0.get("band"):
            raise LookupError("not_wifi")
        reps = []
        try:
            reps = await fb.get("/repeater/") or []
        except FreeboxError:
            pass
        rep = next((r for r in reps if lk0.get("via") == "repeater"), None)
        ref_ip = (rep.get("ip") or {}).get("v4") if rep else fb.base.split("//")[-1].split("/")[0].split(":")[0]
        dev_f = asyncio.ensure_future(asyncio.to_thread(net.ping, ip, PING_COUNT))
        ref_f = asyncio.ensure_future(asyncio.to_thread(net.ping, ref_ip, PING_COUNT)) if ref_ip else None
        samples, t0 = [], time.time()
        while not dev_f.done() or (ref_f and not ref_f.done()):
            try:
                samples.append({"t": round(time.time() - t0, 1), **link_of(await fb.get(path))})
            except FreeboxError:
                pass
            job["progress"] = min(90, int(100 * (time.time() - t0) / (PING_COUNT * 0.6 + 4)))
            await asyncio.sleep(SAMPLE_EVERY)
        dev, ref = await dev_f, (await ref_f if ref_f else None)
        job["progress"] = 95
        link = samples[-1] if samples else lk0
        env = None
        try:
            aps = await fb.get("/wifi/ap/") or []
            ap = next((a for a in aps if (a.get("config") or {}).get("band") == link.get("band")
                       and (a.get("status") or {}).get("state") == "active"), None)
            if ap:
                ch = (ap.get("status") or {}).get("primary_channel")
                usage = await fb.get(f"/wifi/ap/{ap['id']}/channel_usage/") or []
                neigh = await fb.get(f"/wifi/ap/{ap['id']}/neighbors/") or []
                here = next((u for u in usage if u.get("channel") == ch), {})
                env = {"channel": ch, "busy_pct": here.get("rx_busy_percent"), "neighbors": len(neigh),
                       "neighbors_same_channel": sum(1 for n in neigh if n.get("channel") == ch),
                       "usage": [{"channel": u["channel"], "busy": u.get("rx_busy_percent")} for u in usage],
                       "best_channel": min(usage, key=lambda u: u.get("rx_busy_percent", 100))["channel"] if usage else None}
        except FreeboxError:
            pass
        wcfg = {}
        try:
            wcfg = await fb.get("/wifi/config/") or {}
        except FreeboxError:
            pass
        bh = next((b for b in (rep or {}).get("backhaul") or [] if b.get("best")), None)
        return {"mac": mac, "ip": ip, "link": link, "samples": samples, "ping": dev,
                "baseline": ref and {**ref, "target": "repeater" if rep else "freebox"},
                "repeater": rep and {"name": rep.get("name"), "ip": ref_ip,
                                     "backhaul": bh and {"band": bh.get("band"), "signal": bh.get("signal"), "placement": bh.get("placement_str"),
                                                         "mbps": round(bh["throughput"] / 1000) if bh.get("throughput") else None}},
                "environment": env, "power_saving": wcfg.get("power_saving")}


def analyse(r):
    F = []

    def add(sev, code, **v):
        F.append({"section": "wifi", "sev": sev, "code": code, "v": v})

    link, samples = r["link"], r["samples"]
    sig = [s["signal"] for s in samples if s.get("signal") is not None] or ([link["signal"]] if link.get("signal") is not None else [])
    band = link.get("band")
    if sig:
        avg, lo, hi = round(statistics.mean(sig)), min(sig), max(sig)
        v = dict(avg=avg, lo=lo, hi=hi)
        add(*(("critical", "wt_signal_crit") if avg <= -80 else ("warning", "wt_signal_warn") if avg <= -72 else ("ok", "wt_signal_ok")), **v)
        if hi - lo >= 10:
            add("warning", "wt_unstable", delta=hi - lo)
    sessions = [s.get("session") for s in samples if s.get("session") is not None]
    resets = sum(1 for a, b in zip(sessions, sessions[1:]) if b < a)
    aps = {s.get("ap_mac") for s in samples if s.get("ap_mac")}
    if resets or len(aps) > 1:
        add("critical", "wt_roaming", resets=resets, aps=len(aps))
    elif sessions and sessions[-1] < 600:
        add("warning", "wt_recent", s=sessions[-1])
    rates = [x for x in (link.get("phy_rx"), link.get("phy_tx")) if x is not None]
    if rates and min(rates) < (20 if band == "2d4g" else 100):
        add("warning", "wt_low_rate", rx=link.get("phy_rx"), tx=link.get("phy_tx"))
    if link.get("standard") in ("a", "b", "g"):
        add("warning", "wt_legacy", std=link["standard"])
    p, base = r["ping"] or {}, r["baseline"]
    if p.get("received"):
        how = "ping" if p.get("method") == "icmp" else f"TCP {p.get('port')}"
        m = {"code": "wt_measure", "v": {"how": how, "avg": p["avg"], "p95": p["p95"], "jitter": p["jitter"], "loss": p["loss_pct"]}}
        if p["loss_pct"] >= 5:
            add("critical", "wt_loss_crit", m=m)
        elif p["loss_pct"] > 0:
            add("warning", "wt_loss_warn", m=m)
        if p["avg"] > 100 or p["p95"] > 250:
            add("critical", "wt_latency_crit", m=m)
        elif p["avg"] > 30 or p["jitter"] > 30:
            add("warning", "wt_latency_warn", m=m)
        elif p["loss_pct"] == 0:
            add("ok", "wt_responsive", m=m)
    else:
        add("critical", "wt_no_answer")
    if base and base.get("received"):
        v = dict(ref=base["target"], avg=base["avg"], loss=base["loss_pct"])
        if base["loss_pct"] >= 5 or base["avg"] > 30:
            add("warning", "wt_tester_weak", **v)
        elif p.get("received") and (p["loss_pct"] - base["loss_pct"] >= 5 or p["avg"] - base["avg"] > 30):
            add("info", "wt_device_side", **v)
    bh = (r.get("repeater") or {}).get("backhaul")
    if bh:
        v = dict(band=bh["band"], signal=bh["signal"], placement=bh["placement"], mbps=bh["mbps"])
        add(*(("critical", "wt_rep_far") if bh.get("placement") == "weak" or (bh.get("signal") or 0) <= -78
              else ("info", "wt_rep_fair") if (bh.get("signal") or 0) <= -72 else ("ok", "wt_rep_ok")), **v)
    env = r.get("environment")
    if env:
        busy = env.get("busy_pct") or 0
        v = dict(ch=env["channel"], busy=env.get("busy_pct"), neigh=env["neighbors"], same=env["neighbors_same_channel"], best=env.get("best_channel"))
        add(*(("critical", "wt_channel_crit") if busy >= 50 else ("warning", "wt_channel_warn") if busy >= 25 else ("ok", "wt_channel_ok")), **v)
    if r.get("power_saving"):
        add("info", "wt_power_saving")
    order = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
    F.sort(key=lambda f: order[f["sev"]])
    return F, max(0, 100 - sum(W[f["sev"]] for f in F))


def last(mac):
    r = db.one("SELECT * FROM wifi_tests WHERE mac=? ORDER BY id DESC LIMIT 1", (mac,))
    if r:
        r["result"] = json.loads(r["result"])
    return r


def view(r, lang):
    if not r:
        return None
    res = r["result"]
    return {"id": r["id"], "ts": r["ts"], "score": r["score"], "link": res["link"], "ip": res["ip"],
            "ping": res["ping"], "baseline": res["baseline"], "environment": res["environment"],
            "samples": [{"t": s["t"], "signal": s.get("signal")} for s in res["samples"]],
            "findings": [texts.render(f, lang) for f in res["findings"]]}
