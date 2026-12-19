"""Corrections en un clic. Le navigateur n'envoie qu'un identifiant : les appels Freebox sont définis ici."""

import re

from ..freebox.client import FreeboxError

FIXES = {
    "wifi_power_saving_off": [("PUT", "/wifi/config/", {"power_saving": False})],
    "wifi_power_saving_on": [("PUT", "/wifi/config/", {"power_saving": True})],
    "wifi_planning_off": [("PUT", "/wifi/planning/", {"use_planning": False})],
    "ipv6_firewall_on": [("PUT", "/connection/ipv6/config/", {"ipv6_firewall": True})],
    "remote_access_off": [("PUT", "/connection/config/", {"remote_access": False})],
    "api_remote_off": [("PUT", "/connection/config/", {"api_remote_access": False})],
    "token_request_off": [("PUT", "/connection/config/", {"allow_token_request": False})],
    "upnp_off": [("PUT", "/upnpigd/config/", {"enabled": False})],
}
ID_RE = re.compile(r"^([a-z0-9_]+)(:[A-Za-z0-9_-]{1,40}){0,2}$")
# Un réseau Wi-Fi (BSS) est désigné par son adresse (ex. F4:CA:E5:12:34:56) : elle contient des « : »
WPS_RE = re.compile(r"^wps_off:([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}|[A-Za-z0-9_-]{1,40})$")


def calls(fix_id):
    """Appels Freebox d'une correction. ValueError pour tout identifiant inconnu ou mal formé."""
    m = WPS_RE.match(fix_id or "")
    if m:
        return [("PUT", f"/wifi/bss/{m.group(1)}", {"config": {"wps_enabled": False}})]
    if not ID_RE.match(fix_id or ""):
        raise ValueError("fix_unknown")
    if fix_id in FIXES:
        return FIXES[fix_id]
    kind, *args = fix_id.split(":")
    if kind == "wifi_channel" and len(args) == 2 and args[0].isdigit() and args[1] in ("1", "6", "11"):
        return [("PUT", f"/wifi/ap/{int(args[0])}", {"config": {"primary_channel": int(args[1])}})]
    if fix_id == "reboot:server":
        return [("POST", "/system/reboot/", None)]
    if kind == "reboot" and len(args) == 2 and args[1].isdigit():
        if args[0] == "repeater":
            return [("POST", f"/repeater/{int(args[1])}/reboot", None)]
        if args[0] == "player":
            return [("POST", f"/player/{int(args[1])}/api/v6/system/reboot", None)]
    if fix_id == "tuya_block_on":
        return []                                 # traité par le gestionnaire Tuya (profil « Tuya local »)
    raise ValueError("fix_unknown")


async def apply(fb, tuya, fix_id):
    plan = calls(fix_id)
    if fix_id == "tuya_block_on":
        return await tuya.set_cloud(fb, True)
    for method, path, body in plan:
        await fb.request(method, path, body)
    return {"ok": True}


__all__ = ["calls", "apply", "FreeboxError"]
