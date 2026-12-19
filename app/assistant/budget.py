"""Budget de l'assistant : au plus LIMIT % de la fenêtre de 5 h de l'abonnement Claude.

Mesure : en mode « stream-json », Claude Code émet des « rate_limit_event » qui donnent
l'utilisation de la fenêtre de 5 h (pour un abonnement claude.ai). L'assistant se voit attribuer
la hausse qu'il provoque (utilisation après − utilisation connue avant). Si l'utilisation n'est
pas communiquée, la part est estimée d'après le coût de la requête, converti avec un rapport
appris sur les requêtes mesurées (ou, à défaut, une capacité de fenêtre prudente réglable).
Ce découpage est prudent : un usage de Claude en parallèle sur le PC est aussi compté.
"""

import statistics
import time

from .. import db

WINDOW = 5 * 3600
DEFAULT_LIMIT = 20.0            # % de la fenêtre de 5 h
DEFAULT_CAPACITY_USD = 5.0      # estimation prudente d'une fenêtre, en coût équivalent (à défaut de mesure)
STALE = 15 * 60                 # une utilisation « avant » plus vieille ne sert plus de référence


def settings():
    s = db.get_setting("assistant") or {}
    return {"limit": float(s.get("limit", DEFAULT_LIMIT)), "capacity_usd": float(s.get("capacity_usd", DEFAULT_CAPACITY_USD)),
            "model": s.get("model", "sonnet"), "max_turns": int(s.get("max_turns", 8)),
            "report": s.get("report", {"enabled": True, "weekday": 0, "hour": 8, "recipients": "admins"})}


def norm(u):
    """Utilisation en % (Claude Code peut la donner en fraction 0-1 ou en pourcentage)."""
    if u is None:
        return None
    u = float(u)
    return round(u * 100, 2) if u <= 1.0 else round(u, 2)


def last_known():
    """Dernière utilisation connue de la fenêtre : (utilisation %, fin de fenêtre, instant)."""
    r = db.one("SELECT util_after, window_reset, ts FROM ai_usage WHERE util_after IS NOT NULL ORDER BY id DESC LIMIT 1")
    o = db.get_setting("assistant_last_util")
    cands = [x for x in ((r["util_after"], r["window_reset"], r["ts"]) if r else None, tuple(o) if o else None) if x]
    return max(cands, key=lambda x: x[2]) if cands else None


def observe(util, reset):
    """Utilisation vue hors requête de l'assistant (rien à attribuer) : sert de référence."""
    if util is not None:
        db.set_setting("assistant_last_util", [norm(util), reset, int(time.time())])


def pct_per_usd():
    """Rapport appris : points de fenêtre par dollar estimé, sur les requêtes mesurées."""
    rows = db.q("SELECT share, cost_usd FROM ai_usage WHERE measured=1 AND cost_usd>0.002 AND share>0 ORDER BY id DESC LIMIT 30")
    if len(rows) >= 3:
        return statistics.median(r["share"] / r["cost_usd"] for r in rows), True
    return 100.0 / settings()["capacity_usd"], False


def window_now(now=None):
    """Fenêtre en cours : (début, fin) ; la fin vient de Claude Code si on la connaît."""
    now = now or time.time()
    lk = last_known()
    if lk and lk[1] and now < lk[1] <= now + WINDOW + 60:      # fin de fenêtre plausible
        return lk[1] - WINDOW, lk[1]
    return now - WINDOW, None


def used(now=None):
    """Part de la fenêtre de 5 h déjà consommée par l'assistant (points de %)."""
    now = now or time.time()
    start, end = window_now(now)
    if end:
        r = db.one("SELECT COALESCE(SUM(share),0) AS s FROM ai_usage WHERE (window_reset=? OR (window_reset IS NULL AND ts>=?))", (end, int(start)))
    else:
        r = db.one("SELECT COALESCE(SUM(share),0) AS s FROM ai_usage WHERE ts>=?", (int(start),))
    return round(r["s"], 2)


def status(now=None):
    now = now or time.time()
    st = settings()
    u = used(now)
    start, end = window_now(now)
    lk = last_known()
    ratio, learned = pct_per_usd()
    return {"limit": st["limit"], "used": u, "remaining": max(0.0, round(st["limit"] - u, 2)),
            "window_end": end, "window_start": int(start),
            "account_util": lk[0] if lk and end else None,
            "measured": bool(db.one("SELECT 1 FROM ai_usage WHERE measured=1 AND ts>=?", (int(start),))),
            "ratio_learned": learned, "pct_per_usd": round(ratio, 2),
            "max_usd": round(max(0.0, st["limit"] - u) / ratio, 3) if ratio else None}


def check():
    """None si une requête peut partir ; sinon le motif du refus."""
    s = status()
    if s["remaining"] <= 0.2:
        return {"code": "ai_budget_exhausted", "used": s["used"], "limit": s["limit"], "resets": s["window_end"] or s["window_start"] + WINDOW}
    if s["account_util"] is not None and s["account_util"] >= 98:
        return {"code": "ai_account_limit", "util": s["account_util"]}
    return None


def record(kind, user_id, model, before, after, reset, cost, tin, tout, duration_ms, status_):
    """Enregistre une requête et la part de fenêtre qui lui revient."""
    now = time.time()
    after = norm(after)
    if not reset and before and before[1] and before[1] > now:
        reset = before[1]                     # pas d'information dans cette réponse : même fenêtre que la précédente
    measured = 0
    share = None
    if after is not None and before and before[0] is not None and now - before[2] < STALE and (not reset or before[1] in (None, reset)):
        share, measured = max(0.0, after - before[0]), 1
    if share is None:
        ratio, _ = pct_per_usd()
        share = round((cost or 0) * ratio, 3)
    db.run("INSERT INTO ai_usage(ts, kind, user_id, model, window_reset, util_before, util_after, share, measured, cost_usd, tokens_in, tokens_out, duration_ms, status) "
           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (int(now), kind, user_id, model, reset, before[0] if before else None, after, round(share, 3), measured, cost, tin, tout, duration_ms, status_))
    return round(share, 3), bool(measured)


def history(hours=168):
    return db.q("SELECT ts, kind, share, measured, cost_usd, model, status FROM ai_usage WHERE ts>=? ORDER BY ts",
                (int(time.time() - hours * 3600),))
