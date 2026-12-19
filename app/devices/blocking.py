"""Blocage et isolement d'un appareil sur la Freebox.

- Blocage Wi-Fi : filtrage MAC du Wi-Fi en mode « liste noire » (repris de freebox-audit).
  Sans effet sur un appareil câblé, et contournable en changeant d'adresse MAC.
- Isolement Internet : l'appareil est placé dans le profil Freebox « home-guardian isolement »,
  dont l'accès Internet est refusé en permanence (même mécanisme que la coupure du cloud Tuya
  de home-hub). Il reste joignable sur le réseau local. Fonctionne en Wi-Fi comme en filaire.
"""

from ..freebox.client import FreeboxError

ISOLATION_PROFILE = "home-guardian isolement"


async def wifi_block(fb, mac, comment="home-guardian"):
    cfg = await fb.get("/wifi/config/") or {}
    state = cfg.get("mac_filter_state")
    if state == "whitelist":
        raise FreeboxError("Le filtrage MAC Wi-Fi de la box est en mode liste blanche : aucun changement fait.",
                           "whitelist_mode")
    filters = await fb.get("/wifi/mac_filter/") or []
    if not any((f.get("mac") or "").lower() == mac and f.get("type") == "blacklist" for f in filters):
        await fb.request("POST", "/wifi/mac_filter/", {"mac": mac.upper(), "comment": comment[:60], "type": "blacklist"})
    if state != "blacklist":
        await fb.request("PUT", "/wifi/config/", {"mac_filter_state": "blacklist"})
    return {"filter_enabled_now": state != "blacklist"}


async def wifi_unblock(fb, mac):
    for f in await fb.get("/wifi/mac_filter/") or []:
        if (f.get("mac") or "").lower() == mac and f.get("type") == "blacklist":
            await fb.request("DELETE", f"/wifi/mac_filter/{f['id']}")


async def _profile_id(fb, create=True):
    for p in await fb.get("/profile/") or []:
        if p.get("name") == ISOLATION_PROFILE:
            return p["id"]
    if not create:
        return None
    p = await fb.request("POST", "/profile/", {"name": ISOLATION_PROFILE,
                                               "icon": "/resources/images/profile/profile_05.png"})
    return p["id"]


async def isolate(fb, mac):
    pid = await _profile_id(fb)
    nc = await fb.get(f"/network_control/{pid}") or {}
    macs = sorted({m.lower() for m in nc.get("macs") or []} | {mac})
    r = await fb.request("PUT", f"/network_control/{pid}", {
        "profile_id": pid, "macs": macs, "override": True, "override_mode": "denied", "override_until": 0})
    if mac not in {m.lower() for m in (r or {}).get("macs") or macs}:
        raise FreeboxError("La box n'a pas ajouté l'appareil au profil d'isolement "
                           "(il appartient peut-être déjà à un autre profil).", "profile_conflict")
    return r


async def unisolate(fb, mac):
    pid = await _profile_id(fb, create=False)
    if pid is None:
        return None
    nc = await fb.get(f"/network_control/{pid}") or {}
    macs = sorted({m.lower() for m in nc.get("macs") or []} - {mac})
    return await fb.request("PUT", f"/network_control/{pid}", {
        "profile_id": pid, "macs": macs, "override": True, "override_mode": "denied", "override_until": 0})
