"""Textes côté serveur (messages Telegram) : mêmes dictionnaires FR / EN que l'interface."""

import json
import re
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "static" / "i18n"
PRESENCE_CLASSES = ("presence", "occupancy", "motion", "moving")


@lru_cache(maxsize=2)
def _dict(lang):
    return json.loads((DIR / f"{'en' if lang == 'en' else 'fr'}.json").read_text(encoding="utf-8"))


def t(key, lang="fr", **v):
    s = _dict(lang).get(key)
    if s is None:
        return key
    return re.sub(r"\{(\w+)\}", lambda m: str(v.get(m.group(1), "")), s)


def duration(sec, lang="fr"):
    sec = int(sec or 0)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min"
    if sec < 86400:
        return f"{sec // 3600} h {sec % 3600 // 60:02d}"
    d = sec // 86400
    return f"{d} {'d' if lang == 'en' else 'j'} {sec % 86400 // 3600} h"


def event_text(e, lang="fr"):
    """Portage de events_text.js : la phrase du fil d'activité, pour un message."""
    d = e.get("data") or {}
    v = {**d, "name": d.get("name") or d.get("ip") or e.get("device") or t("ev.unknown_device", lang)}
    k = "ev." + e["type"]
    if e["type"] == "device.identity_changed" and d.get("changes"):
        ch = d["changes"]
        parts = []
        if ch.get("opened_ports"):
            parts.append(t("ev.change.ports", lang, ports=", ".join(map(str, ch["opened_ports"]))))
        if ch.get("os"):
            parts.append(t("ev.change.os", lang, **{"from": ch["os"][0], "to": ch["os"][1]}))
        v["changes"] = " · ".join(parts)
    if e["type"] == "device.trust_changed":
        v["trust"] = t("dev.trust." + str(d.get("trust")), lang)
    if e["type"] == "home.switch":
        k += "_on" if d.get("on") else "_off"
        v["ch"] = t("home.channel", lang, n=d.get("dp")) if (d.get("channels") or 0) > 1 else ""
    if e["type"] == "auto.decision":
        v["status"] = t("auto.status." + str(d.get("status")), lang)
    if e["type"] in ("sensor.on", "sensor.off"):
        if d.get("device_class") in PRESENCE_CLASSES:
            k += "_presence"
        v["sensor"] = d.get("sensor_name") or ""
    if e["type"] == "sensor.discovered":
        v["label"] = d.get("label") or ""
    if e["type"] == "home.cloud":
        k += "_cut" if d.get("blocked") else "_open"
    if e["type"] == "home.scene" and d.get("failed"):
        k += "_partial"
    if e["type"] in ("network.checkup", "network.alert"):
        v["extra"] = (" — " + " · ".join(x.get(lang if lang == "en" else "fr", "") for x in d.get("new_critical") or [])) if d.get("new_critical") else ""
        v["delta"] = f" ({'+' if d['score'] > d['prev'] else ''}{d['score'] - d['prev']})" if d.get("prev") is not None and d.get("prev") != d.get("score") else ""
    if e["type"] in ("network.outage", "network.restored"):
        v["kind"] = t("out.kind." + str(d.get("kind")), lang)
        v["dur"] = duration(d.get("duration"), lang)
        if d.get("began"):
            from datetime import datetime
            v["since"] = datetime.fromtimestamp(d["began"]).strftime("%H:%M")
    if e["type"] == "system.health":
        vals = dict(d.get("values") or {})
        if vals.get("error"):
            vals["error"] = t("err." + str(vals["error"]), lang) if t("err." + str(vals["error"]), lang) != "err." + str(vals["error"]) else vals["error"]
        if vals.get("ts") or vals.get("since"):
            from datetime import datetime
            vals["when"] = datetime.fromtimestamp(vals.get("ts") or vals.get("since")).strftime("%d/%m %H:%M")
        hk = f"health.{d.get('check')}.{d.get('code')}"
        v["msg"] = t(hk, lang, **vals)
        if v["msg"] == hk:
            v["msg"] = t("health.any." + str(d.get("code")), lang, **vals)
        v["what"] = t(f"health.name.{d.get('check')}", lang)
        if d.get("code") == "recovered":
            k += "_ok"
    if e["type"] in ("vacation.on", "vacation.off"):
        v["how"] = t("vac.trigger." + str(d.get("trigger")), lang)
    if e["type"] == "backup.failed":
        v["error"] = t("err." + str(d.get("error")), lang)
    s = t(k, lang, **v)
    return e["type"] if s == k else re.sub(r"\s{2,}", " ", s).strip()
