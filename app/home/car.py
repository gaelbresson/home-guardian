"""Voiture : Dacia Spring (et autres Renault/Dacia électriques) via le compte de l'appli My Dacia.

Passe par renault-api, l'API non officielle des applis My Dacia / My Renault (celle de l'intégration
Renault de Home Assistant). La voiture ne remonte ses données que de loin en loin et Renault coupe
les comptes trop sollicités : relevé toutes les POLL_EVERY secondes, rafraîchissement manuel limité.
Le mot de passe est chiffré comme les autres secrets ; le dernier relevé est gardé en base.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta

from .. import db, events, security

log = logging.getLogger("hg.car")
POLL_EVERY = 20 * 60
MIN_REFRESH = 120
LOCALE = "fr_FR"
HISTORY_MONTHS = 12
MIN_KWH = 0.5           # en dessous : branchement interrompu aussitôt, pas une recharge
YEAR_END = 11           # relevé annuel de la copropriété : décembre → novembre
AUTO_FROM = "2026-12"   # avant : mois saisis à la main (relevé fourni) ; ensuite : relevés Renault


# Prix du kWh, Tarif Bleu EDF option Base, TTC, puissance 3 à 6 kVA : (premier mois d'application, €/kWh).
# Les révisions tombent le 1er février et le 1er août ; les suivantes s'ajoutent dans l'appli.
TRV_BASE = [("2024-02", 0.2516), ("2025-02", 0.2016), ("2025-08", 0.1952), ("2026-02", 0.1940), ("2026-08", 0.2001)]


class CarError(Exception):
    pass


def config():
    email = db.get_setting("car_email")
    return {"email": email, "configured": bool(email and security.get_secret("car_password"))}


def set_config(email, password):
    db.set_setting("car_email", (email or "").strip() or None)
    if password is not None:
        security.set_secret("car_password", password or None)
    if not email:
        security.set_secret("car_password", None)
        db.set_setting("car_state", None)


def state():
    return db.get_setting("car_state") or {"ts": None, "error": None, "vehicles": []}


def _save(**kw):
    db.set_setting("car_state", {**state(), **kw})


# ==========================================================================
# Accès au compte (isolé pour les tests)
# ==========================================================================
async def _connect(http, email, password):
    """Connexion au compte ; renvoie [(nom, modèle, véhicule renault-api)]."""
    from renault_api.gigya.exceptions import InvalidCredentialsException, PendingTwoFactorAuthenticationException
    from renault_api.renault_client import RenaultClient
    client = RenaultClient(websession=http, locale=LOCALE)
    try:
        await client.session.login(email, password)
    except InvalidCredentialsException:
        raise CarError("car_login")
    except PendingTwoFactorAuthenticationException:
        # shortcut: comptes à double authentification non gérés, à ajouter si un compte en a besoin
        raise CarError("car_2fa")
    out = []
    for account in await client.get_api_accounts():
        try:
            vehicles = await account.get_api_vehicles()
        except Exception:   # comptes sans véhicule (MyRenault vide, etc.)
            continue
        for v in vehicles:
            det = await v.get_details()
            model = det.get_model_label() if det else None
            brand = det.get_brand_label() if det else None
            out.append((det.registrationNumber if det and det.registrationNumber else model or v.vin,
                        " ".join(x for x in (brand, model) if x) or None, v))
    if not out:
        raise CarError("car_no_vehicle")
    return out


async def _read(v, prev=None):
    """Dernières valeurs connues d'un véhicule ; un relevé refusé par la voiture est simplement absent."""
    from renault_api.exceptions import RenaultException

    async def get(fn):
        try:
            return await fn()
        except RenaultException as e:
            log.debug("Voiture : %s", e)
            return None

    out = {}
    if b := await get(v.get_battery_status):
        out.update(battery=b.batteryLevel, autonomy=b.batteryAutonomy, battery_ts=b.timestamp,
                   plugged=None if b.plugStatus is None or b.plugStatus < 0 else b.plugStatus == 1,
                   charging=None if b.chargingStatus is None else b.chargingStatus == 1.0,
                   remaining_min=b.chargingRemainingTime,
                   # shortcut: kW supposés (Spring) ; la Zoe phase 1 donne des W, à convertir si besoin
                   power_kw=b.chargingInstantaneousPower)
    if c := await get(v.get_cockpit):
        out["mileage"] = c.totalMileage
    if h := await get(v.get_hvac_status):
        out.update(ext_temp=h.externalTemperature, hvac=h.hvacStatus)
    if loc := await get(v.get_location):
        out.update(lat=loc.gpsLatitude, lon=loc.gpsLongitude, location_ts=loc.lastUpdateTime)
    out["months"], out["months_done"] = await _history(v, prev or {})
    return out


def month_starts(n, now=None):
    """Débuts (heure locale, sans fuseau) des n derniers mois, du plus récent au plus ancien."""
    d = (now or datetime.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out = []
    for _ in range(n):
        out.append(d)
        d = (d - timedelta(days=1)).replace(day=1)
    return out


async def _history(v, prev):
    """Recharges des HISTORY_MONTHS derniers mois, demandées mois par mois : sur une longue période,
    Renault en omet. Un mois clos déjà relevé n'est plus redemandé ; le mois en cours et le précédent
    le sont à chaque relevé (une recharge à cheval sur deux mois remonte après coup)."""
    from renault_api.exceptions import RenaultException
    months = {m["month"]: m for m in prev.get("months") or []}
    done = set(prev.get("months_done") or [])
    starts = month_starts(HISTORY_MONTHS)
    for i, start in enumerate(starts):
        key = start.strftime("%Y-%m")
        if key in done and i >= 2:
            continue
        end = (start + timedelta(days=32)).replace(day=1)
        try:
            ch = await v.get_charges(start.astimezone(), end.astimezone())
            charges = (ch.raw_data or {}).get("charges") or []
        except RenaultException as e:
            if getattr(e, "error_code", None) != "err.func.wired.notFound":
                log.debug("Voiture, recharges de %s : %s", key, e)
                continue
            charges = []   # Renault : aucune recharge ce mois-là
        months.pop(key, None)
        months.update({m["month"]: m for m in monthly(charges) if m["month"] == key})
        done.add(key)
    keys = {s.strftime("%Y-%m") for s in starts}
    return [months[k] for k in sorted(months, reverse=True) if k in keys], sorted(done & keys)


def monthly(charges):
    """Recharges regroupées par mois (heure locale), du plus récent au plus ancien."""
    months = {}
    for c in charges:
        if (c.get("chargeEnergyRecovered") or 0) < MIN_KWH:
            continue
        try:
            m = datetime.fromisoformat(c["chargeStartDate"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m")
        except (KeyError, AttributeError, ValueError):
            continue
        x = months.setdefault(m, {"month": m, "count": 0, "kwh": 0.0, "minutes": 0})
        x["count"] += 1
        x["kwh"] += c.get("chargeEnergyRecovered") or 0
        x["minutes"] += c.get("chargeDuration") or 0
    return [{**x, "kwh": round(x["kwh"], 2)} for _, x in sorted(months.items(), reverse=True)]


# ==========================================================================
# Relevé annuel (copropriété) : mois saisis + mois relevés chez Renault, majorés des pertes de charge
# ==========================================================================
def ledger_settings():
    s = db.get_setting("car_ledger") or {}
    return {"uplift": float(s.get("uplift", 8.7)), "manual": dict(s.get("manual") or {}), "auto": dict(s.get("auto") or {}),
            "prices": dict(s.get("prices") or {}), "paid": dict(s.get("paid") or {}),
            "header": str(s.get("header") or "")}


def set_header(text):
    """Identité portée en tête du rapport PDF (nom, lot, place de parking…)."""
    s = ledger_settings()
    s["header"] = (text or "").strip()[:200]
    _save_ledger(s)


def prices():
    """[(mois de début, €/kWh, source)] : barème intégré, complété ou corrigé dans l'appli."""
    s = ledger_settings()["prices"]
    table = {m: (p, "builtin") for m, p in TRV_BASE}
    table.update({m: (float(p), "manual") for m, p in s.items() if p is not None})
    return [(m, p, src) for m, (p, src) in sorted(table.items())]


def price_for(month, table=None):
    """Prix en vigueur au 1er du mois (None avant le premier barème connu)."""
    cur = None
    for m, p, _ in table or prices():
        if m <= month:
            cur = p
    return cur


def set_price(month, price):
    """Ajoute ou corrige un prix (price=None : retire la saisie, le barème intégré reprend)."""
    s = ledger_settings()
    if price is None:
        s["prices"].pop(month, None)
    else:
        s["prices"][month] = round(float(price), 4)
    _save_ledger(s)


def set_paid(month, amount):
    """Montant versé à la copropriété pour ce mois (provision) ; None l'efface."""
    s = ledger_settings()
    if amount is None:
        s["paid"].pop(month, None)
    else:
        s["paid"][month] = round(float(amount), 2)
    _save_ledger(s)


def set_paid_year(end_year, amount, only_empty=True):
    """Même provision pour les 12 mois de l'exercice (par défaut sans écraser les mois déjà saisis)."""
    s = ledger_settings()
    for m in _year_months(end_year):
        if not only_empty or m not in s["paid"]:
            if amount is None:
                s["paid"].pop(m, None)
            else:
                s["paid"][m] = round(float(amount), 2)
    _save_ledger(s)


def _next_revision(month):
    y, m = int(month[:4]), int(month[5:])
    return f"{y:04d}-08" if m < 8 else f"{y + 1:04d}-02"


def _save_ledger(s):
    db.set_setting("car_ledger", s)


def set_uplift(pct):
    s = ledger_settings()
    s["uplift"] = round(max(0.0, min(float(pct), 50.0)), 2)
    _save_ledger(s)


def set_month(month, count=None, kwh=None):
    """Saisie à la main d'un mois (prioritaire sur Renault) ; None/None l'efface."""
    s = ledger_settings()
    if count is None and kwh is None:
        s["manual"].pop(month, None)
    else:
        s["manual"][month] = {"count": int(count or 0), "kwh": round(float(kwh or 0), 2)}
    _save_ledger(s)


def record_auto(vehicles):
    """Recopie les mois relevés chez Renault (toutes voitures confondues) dans le relevé, à partir de AUTO_FROM.
    Gardés ici car l'historique Renault ne remonte que sur HISTORY_MONTHS. Annonce chaque nouvelle recharge."""
    s = ledger_settings()
    done = set().union(*[set(v.get("months_done") or []) for v in vehicles]) if vehicles else set()
    for key in sorted(k for k in done if k >= AUTO_FROM):
        rows = [m for v in vehicles for m in v.get("months") or [] if m["month"] == key]
        new = {"count": sum(m["count"] for m in rows), "kwh": round(sum(m["kwh"] for m in rows), 2)}
        if not rows:
            new["empty"] = True     # Renault ne connaît aucune recharge : vraie absence ou trou dans ses données
        old = s["auto"].get(key)
        if old and new["count"] > old["count"]:
            events.publish("car.charge", {"month": key, "count": new["count"],
                                          "kwh": round(new["kwh"] - old["kwh"], 2)}, "notice")
        s["auto"][key] = new
    _save_ledger(s)


def _year_months(end_year):
    """Les 12 mois (AAAA-MM) de l'exercice qui se termine en YEAR_END de end_year."""
    out, y, m = [], end_year, YEAR_END
    for _ in range(12):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def ledger():
    s = ledger_settings()
    k = 1 + s["uplift"] / 100
    keys = sorted({*s["manual"], *s["auto"]})
    table = prices()
    last_price_month = table[-1][0]
    now = datetime.now()
    last = now.year + (now.month > YEAR_END)
    first = int(keys[0][:4]) + (int(keys[0][5:]) > YEAR_END) if keys else last
    years = []
    for end_year in range(last, first - 1, -1):
        rows = []
        for key in _year_months(end_year):
            if key in s["manual"]:
                rows.append({"month": key, **s["manual"][key], "source": "manual"})
            elif key in s["auto"]:
                a = s["auto"][key]
                rows.append({"month": key, "count": a["count"], "kwh": round(a["kwh"] * k, 2), "battery_kwh": a["kwh"],
                             "source": "renault", "empty": bool(a.get("empty"))})
            else:
                rows.append({"month": key, "count": None, "kwh": None, "source": None})
        for r in rows:
            r["price"] = price_for(r["month"], table)
            r["cost"] = round(r["kwh"] * r["price"], 2) if r["kwh"] is not None and r["price"] is not None else None
            r["price_stale"] = r["price"] is not None and r["month"] >= _next_revision(last_price_month)
            r["paid"] = s["paid"].get(r["month"])
        known = [r for r in rows if r["kwh"] is not None]
        years.append({"end_year": end_year, "months": rows, "total_count": sum(r["count"] for r in known),
                      "total_kwh": round(sum(r["kwh"] for r in known), 2),
                      "total_cost": round(sum(r["cost"] for r in known if r["cost"] is not None), 2),
                      "avg_price": round(sum(r["cost"] for r in known if r["cost"] is not None)
                                         / max(0.001, sum(r["kwh"] for r in known if r["cost"] is not None)), 4) if known else None,
                      "complete": len(known) == 12 and f"{end_year:04d}-{YEAR_END:02d}" < now.strftime("%Y-%m")})
        y = years[-1]
        y["total_paid"] = round(sum(r["paid"] for r in rows if r["paid"] is not None), 2)
        y["balance"] = round(y["total_cost"] - y["total_paid"], 2)     # > 0 : reste à payer ; < 0 : trop versé
    return {"uplift": s["uplift"], "year_end": YEAR_END, "auto_from": AUTO_FROM, "years": years, "header": s["header"],
            "prices": [{"from": m, "price": p, "source": src} for m, p, src in table]}


def select(y, frm=None, to=None):
    """Exercice réduit aux mois [frm, to] (AAAA-MM, bornes incluses), totaux recalculés."""
    rows = [r for r in y["months"] if (not frm or r["month"] >= frm) and (not to or r["month"] <= to)]
    if not rows:
        return None
    known = [r for r in rows if r["kwh"] is not None]
    priced = [r for r in known if r["cost"] is not None]
    cost = round(sum(r["cost"] for r in priced), 2)
    paid = round(sum(r["paid"] for r in rows if r.get("paid") is not None), 2)
    return {**y, "months": rows, "total_count": sum(r["count"] for r in known), "total_kwh": round(sum(r["kwh"] for r in known), 2),
            "total_cost": cost, "total_paid": paid, "balance": round(cost - paid, 2),
            "avg_price": round(cost / max(0.001, sum(r["kwh"] for r in priced)), 4) if priced else None,
            "complete": len(known) == len(rows) and rows[-1]["month"] < datetime.now().strftime("%Y-%m"),
            "partial_range": len(rows) < len(y["months"])}


def ledger_csv(end_year, frm=None, to=None):
    y = next((y for y in ledger()["years"] if y["end_year"] == end_year), None)
    y = y and select(y, frm, to)
    if not y:
        return None
    lines = ["mois,Nombre de charges,Energie(Kwh),Prix kWh (EUR TTC),Cout (EUR TTC)"]
    lines += [f"{r['month'][5:]}/{r['month'][:4]},{r['count']},{r['kwh']:.2f},"
              f"{'' if r['price'] is None else format(r['price'], '.4f')},{'' if r['cost'] is None else format(r['cost'], '.2f')}"
              for r in y["months"] if r["kwh"] is not None]
    return "\n".join(lines) + "\n"


COMMANDS = {
    "hvac_on": lambda v, temp: v.set_ac_start(temp),
    "hvac_off": lambda v, temp: v.set_ac_stop(),
    "charge_start": lambda v, temp: v.set_charge_start(),   # Spring : reprise d'une charge en pause
    "charge_stop": lambda v, temp: v.set_charge_stop(),
}


# ==========================================================================
# Relevé périodique et commandes
# ==========================================================================
class CarService:
    def __init__(self):
        self._task = None
        self._http = None
        self._vehicles = None
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def start(self):
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
        await self.reset()

    async def reset(self):
        """Oublie la session (identifiants changés ou session refusée)."""
        self._vehicles = None
        if self._http:
            await self._http.close()
            self._http = None

    async def _loop(self):
        while True:
            if config()["configured"]:
                try:
                    await self.refresh()
                except CarError:
                    pass
                except Exception:
                    log.exception("Voiture")
            await asyncio.sleep(POLL_EVERY)

    async def refresh(self, manual=False):
        async with self._lock:
            if manual and time.time() - self._last < MIN_REFRESH:
                return state()
            self._last = time.time()
            try:
                prev = {x.get("name"): x for x in state()["vehicles"]}
                vehicles = [{"name": n, "model": m, **await _read(v, prev.get(n))} for n, m, v in await self._ensure()]
            except Exception as e:
                await self.reset()
                code = str(e) if isinstance(e, CarError) else "car_unreachable"
                if not isinstance(e, CarError):
                    log.warning("Voiture injoignable : %s", e)
                _save(error=code)
                raise CarError(code) from e
            _save(ts=int(time.time()), error=None, vehicles=vehicles)
            record_auto(vehicles)
            return state()

    async def _ensure(self):
        if self._vehicles is None:
            email, password = db.get_setting("car_email"), security.get_secret("car_password")
            if not (email and password):
                raise CarError("car_not_configured")
            import aiohttp
            self._http = self._http or aiohttp.ClientSession()
            self._vehicles = await _connect(self._http, email, password)
        return self._vehicles

    async def command(self, index, action, temperature=21.0):
        """Envoie un ordre ; la voiture l'exécute à sa prochaine connexion au réseau."""
        from renault_api.exceptions import RenaultException
        async with self._lock:
            try:
                vehicles = await self._ensure()
            except CarError:
                await self.reset()
                raise
            except Exception as e:
                await self.reset()
                raise CarError("car_unreachable") from e
            if not 0 <= index < len(vehicles):
                raise CarError("not_found")
            try:
                await COMMANDS[action](vehicles[index][2], temperature)
            except RenaultException as e:
                raise CarError("car_command_refused", str(e)) from e
            except Exception as e:
                await self.reset()
                raise CarError("car_unreachable") from e
