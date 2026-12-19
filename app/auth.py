"""Authentification : sessions, jetons d'API, rôles, second facteur, ré-authentification.

Règles :
  - Administrateur : second facteur TOTP obligatoire ; tant qu'il n'est pas activé, la
    session ne donne accès qu'à son activation.
  - Membre : second facteur facultatif (exigé à la connexion s'il est activé).
  - Action sensible : ré-authentification récente (« sudo », HG_SUDO_MINUTES) par code
    TOTP, ou mot de passe pour un compte sans TOTP. Jamais possible avec un jeton d'API.
"""

import json
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import HTTPException, Request

from . import config, db, security
from .events import audit

log = logging.getLogger("hg.auth")

COOKIE = "hg_session"
TOKEN_PREFIX = "hg_"
INVITE_TTL = 24 * 3600
STARTUP_CODE: str | None = None


class AuthError(HTTPException):
    def __init__(self, status: int, code: str, **extra):
        super().__init__(status_code=status, detail={"code": code, **extra})


@dataclass
class Principal:
    user: dict
    session: dict | None = None     # None = jeton d'API
    token_id: str | None = None

    @property
    def name(self):
        return self.user["username"]

    @property
    def is_admin(self):
        return self.user["role"] == "admin"

    @property
    def via(self):
        return "ui" if self.session else "assistant" if self.token_id == "assistant" else "api"


# ==========================================================================
# Code de démarrage (affiché dans les journaux du conteneur)
# ==========================================================================
def init_startup_code():
    global STARTUP_CODE
    STARTUP_CODE = security.new_code(10)
    n = db.one("SELECT COUNT(*) AS n FROM users")["n"]
    msg = ("premier compte administrateur" if n == 0
           else "création d'un compte administrateur de secours (mot de passe perdu)")
    log.warning("=" * 64)
    log.warning("Code de démarrage home-guardian : %s  (%s, valable jusqu'au prochain redémarrage)",
                STARTUP_CODE, msg)
    log.warning("=" * 64)
    return STARTUP_CODE


def consume_startup_code(code: str) -> bool:
    global STARTUP_CODE
    if STARTUP_CODE and security.hmac.compare_digest(code.strip().upper(), STARTUP_CODE):
        STARTUP_CODE = None
        return True
    return False


# ==========================================================================
# Limitation des tentatives (par IP et par compte)
# ==========================================================================
_fails: dict[str, deque] = defaultdict(deque)
FAIL_WINDOW, FAIL_MAX = 15 * 60, 6


def too_many(*keys) -> bool:
    now = time.time()
    for k in keys:
        dq = _fails[k]
        while dq and now - dq[0] > FAIL_WINDOW:
            dq.popleft()
        if len(dq) >= FAIL_MAX:
            return True
    return False


def record_fail(*keys):
    for k in keys:
        _fails[k].append(time.time())


def clear_fails(*keys):
    for k in keys:
        _fails.pop(k, None)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ==========================================================================
# Utilisateurs
# ==========================================================================
def user_by_name(name):
    return db.one("SELECT * FROM users WHERE username=?", (name,))


def user_by_id(uid):
    return db.one("SELECT * FROM users WHERE id=?", (uid,))


def admin_count():
    return db.one("SELECT COUNT(*) AS n FROM users WHERE role='admin'")["n"]


def public_user(u, session=None):
    prefs = json.loads(u.get("prefs") or "{}")
    return {
        "id": u["id"], "username": u["username"], "role": u["role"], "lang": u["lang"],
        "prefs": prefs, "mfa_enabled": bool(u["totp_enabled"]),
        "mfa_setup_required": u["role"] == "admin" and not u["totp_enabled"],
        "created": u["created"], "last_login": u["last_login"],
        "sudo_until": session["sudo_until"] if session else 0,
    }


def valid_username(name: str) -> bool:
    import re
    return bool(re.fullmatch(r"[A-Za-z0-9._@-]{2,32}", name or ""))


def create_user(username, password, role, lang=None, created_by="système", source="ui", ip=None):
    if not valid_username(username):
        raise AuthError(400, "username_invalid")
    problem = security.password_problem(password)
    if problem:
        raise AuthError(400, problem)
    if user_by_name(username):
        raise AuthError(409, "username_taken")
    uid = db.run("INSERT INTO users(username, pw_hash, role, lang, created) VALUES(?,?,?,?,?)",
                 (username, security.hash_password(password), role, lang or config.DEFAULT_LANG, db.now()))
    audit(created_by, source, "account.create", username, {"role": role}, ip=ip)
    return user_by_id(uid)


# ==========================================================================
# Sessions
# ==========================================================================
def start_session(user, request: Request, remember: bool, mfa_ok: bool):
    token = security.new_token()
    now = db.now()
    ttl = config.SESSION_MAX_H * 3600 if remember else config.SESSION_IDLE_MIN * 60
    db.run("INSERT INTO sessions(id, user_id, created, last_seen, expires, remember, mfa_ok, sudo_until, "
           "pw_version, ip, ua) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (security.sha256(token), user["id"], now, now, now + ttl, int(remember), int(mfa_ok),
            now + config.SUDO_MIN * 60 if mfa_ok else 0, user["pw_version"], client_ip(request),
            (request.headers.get("user-agent") or "")[:200]))
    db.run("UPDATE users SET last_login=? WHERE id=?", (now, user["id"]))
    return token


def set_cookie(response, request: Request, token: str, remember: bool):
    secure = config.COOKIE_SECURE == "true" or (
        config.COOKIE_SECURE == "auto" and request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=secure, path=cookie_path(request),
                        max_age=config.SESSION_MAX_H * 3600 if remember else None)


def clear_cookie(response, request: Request):
    response.delete_cookie(COOKIE, path=cookie_path(request))


def cookie_path(request: Request) -> str:
    prefix = (request.headers.get("x-forwarded-prefix") or "").rstrip("/")
    return (prefix or "") + "/"


def end_session(token_or_id: str):
    db.run("DELETE FROM sessions WHERE id=? OR id=?", (security.sha256(token_or_id), token_or_id))


def purge_sessions():
    db.run("DELETE FROM sessions WHERE expires < ?", (db.now(),))


# ==========================================================================
# Résolution de l'appelant
# ==========================================================================
def resolve(request: Request) -> Principal | None:
    if hasattr(request.state, "principal"):
        return request.state.principal
    p = None
    authz = request.headers.get("authorization", "")
    if authz.lower().startswith("bearer ") and authz[7:].strip().startswith(TOKEN_PREFIX):
        h = security.sha256(authz[7:].strip())
        t = db.one("SELECT * FROM api_tokens WHERE token_hash=?", (h,))
        if t:
            u = user_by_id(t["user_id"])
            if u and not (u["role"] == "admin" and not u["totp_enabled"]):
                db.run("UPDATE api_tokens SET last_used=? WHERE id=?", (db.now(), t["id"]))
                p = Principal(u, None, t["id"])
        else:
            from .assistant import claude as _ai          # jeton interne et éphémère de l'assistant
            uid = _ai.internal_user(authz[7:].strip())
            u = user_by_id(uid) if uid else None
            if u:
                p = Principal(u, None, "assistant")
    else:
        token = request.cookies.get(COOKIE)
        if token:
            s = db.one("SELECT * FROM sessions WHERE id=?", (security.sha256(token),))
            now = db.now()
            if s and s["expires"] >= now:
                u = user_by_id(s["user_id"])
                if u and u["pw_version"] == s["pw_version"]:
                    if not s["remember"]:
                        db.run("UPDATE sessions SET last_seen=?, expires=? WHERE id=?",
                               (now, now + config.SESSION_IDLE_MIN * 60, s["id"]))
                    elif now - s["last_seen"] > 300:
                        db.run("UPDATE sessions SET last_seen=? WHERE id=?", (now, s["id"]))
                    p = Principal(u, s)
            elif s:
                db.run("DELETE FROM sessions WHERE id=?", (s["id"],))
    request.state.principal = p
    return p


# --- Dépendances FastAPI ----------------------------------------------------
def any_session(request: Request) -> Principal:
    """Connecté, même si l'activation obligatoire du second facteur est en attente."""
    p = resolve(request)
    if not p:
        raise AuthError(401, "not_authenticated")
    return p


def member(request: Request) -> Principal:
    p = any_session(request)
    if p.is_admin and not p.user["totp_enabled"]:
        raise AuthError(403, "mfa_setup_required")
    if p.session and p.user["totp_enabled"] and not p.session["mfa_ok"]:
        raise AuthError(401, "mfa_required")
    return p


def admin(request: Request) -> Principal:
    p = member(request)
    if not p.is_admin:
        raise AuthError(403, "admin_only")
    return p


def session_only(request: Request) -> Principal:
    """Routes de gestion du compte : interdites aux jetons d'API."""
    p = member(request)
    if not p.session:
        raise AuthError(403, "not_with_token")
    return p


def sudo(request: Request) -> Principal:
    p = member(request)
    if not p.session:
        raise AuthError(403, "not_with_token")
    if p.session["sudo_until"] < db.now():
        raise AuthError(403, "sudo_required")
    return p


def sudo_admin(request: Request) -> Principal:
    p = sudo(request)
    if not p.is_admin:
        raise AuthError(403, "admin_only")
    return p
