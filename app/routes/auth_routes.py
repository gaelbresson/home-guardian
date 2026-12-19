"""Connexion, création de compte, profil, second facteur, sessions, jetons d'API."""

import io
import json

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .. import auth, config, db, security
from ..auth import AuthError, Principal
from ..events import audit

router = APIRouter(prefix="/api")

LANGS = {"fr", "en"}
PREF_CHOICES = {"theme": {"auto", "light", "dark"}, "density": {"comfortable", "compact"},
                "accent": {"blue", "teal", "green", "amber", "rose", "violet", "slate"}}


# ==========================================================================
# État et connexion
# ==========================================================================
@router.get("/auth/state")
def state(request: Request):
    p = auth.resolve(request)
    n = db.one("SELECT COUNT(*) AS n FROM users")["n"]
    out = {"setup_needed": n == 0, "version": config.VERSION, "default_lang": config.DEFAULT_LANG, "user": None}
    if p and p.session:
        u = auth.public_user(p.user, p.session)
        u["mfa_pending"] = bool(p.user["totp_enabled"] and not p.session["mfa_ok"])
        out["user"] = u
    return out


class SetupIn(BaseModel):
    code: str = Field(max_length=40)
    username: str = Field(max_length=32)
    password: str = Field(max_length=200)
    lang: str | None = None


@router.post("/auth/setup")
def setup(body: SetupIn, request: Request, response: Response):
    """Premier compte (ou administrateur de secours) avec le code affiché dans les journaux."""
    ip = auth.client_ip(request)
    if auth.too_many(f"ip:{ip}"):
        raise AuthError(429, "too_many_attempts")
    if not auth.consume_startup_code(body.code):
        auth.record_fail(f"ip:{ip}")
        audit(body.username, "ui", "account.setup", body.username, result="refused", ip=ip)
        raise AuthError(403, "code_invalid")
    u = auth.create_user(body.username, body.password, "admin", body.lang, body.username, ip=ip)
    token = auth.start_session(u, request, remember=False, mfa_ok=False)
    auth.set_cookie(response, request, token, False)
    return {"ok": True}


class SignupIn(BaseModel):
    code: str = Field(max_length=40)
    username: str = Field(max_length=32)
    password: str = Field(max_length=200)
    lang: str | None = None


@router.post("/auth/signup")
def signup(body: SignupIn, request: Request, response: Response):
    ip = auth.client_ip(request)
    if auth.too_many(f"ip:{ip}"):
        raise AuthError(429, "too_many_attempts")
    inv = db.one("SELECT * FROM invites WHERE code_hash=? AND used_by IS NULL AND expires>=?",
                 (security.sha256(body.code.strip().upper()), db.now()))
    if not inv:
        auth.record_fail(f"ip:{ip}")
        raise AuthError(403, "code_invalid")
    u = auth.create_user(body.username, body.password, inv["role"], body.lang, body.username, ip=ip)
    db.run("UPDATE invites SET used_by=? WHERE code_hash=?", (u["id"], inv["code_hash"]))
    token = auth.start_session(u, request, remember=False, mfa_ok=False)
    auth.set_cookie(response, request, token, False)
    return {"ok": True}


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)
    code: str | None = Field(None, max_length=20)
    remember: bool = False


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = auth.client_ip(request)
    keys = (f"ip:{ip}", f"user:{body.username.lower()}")
    if auth.too_many(*keys):
        raise AuthError(429, "too_many_attempts")
    u = auth.user_by_name(body.username.strip())
    if not u or not security.check_password(u["pw_hash"], body.password):
        auth.record_fail(*keys)
        audit(body.username, "ui", "auth.login", None, result="refused", ip=ip)
        raise AuthError(401, "bad_credentials")
    mfa_ok = False
    if u["totp_enabled"]:
        if not body.code:
            return {"mfa_required": True}
        if not _check_second_factor(u, body.code):
            auth.record_fail(*keys)
            audit(u["username"], "ui", "auth.login", None, {"step": "mfa"}, result="refused", ip=ip)
            raise AuthError(401, "mfa_invalid")
        mfa_ok = True
    auth.clear_fails(*keys)
    token = auth.start_session(u, request, body.remember, mfa_ok)
    auth.set_cookie(response, request, token, body.remember)
    audit(u["username"], "ui", "auth.login", None, ip=ip)
    return {"ok": True, "mfa_setup_required": u["role"] == "admin" and not u["totp_enabled"]}


def _check_second_factor(u, code: str) -> bool:
    """Code TOTP, ou code de secours (à usage unique)."""
    secret = security.decrypt(u["totp_secret"]) if u["totp_secret"] else None
    if secret and len("".join(c for c in code if c.isdigit())) == 6 and "-" not in code:
        step = security.totp_verify(secret, code, u["totp_last_step"])
        if step:
            db.run("UPDATE users SET totp_last_step=? WHERE id=?", (step, u["id"]))
            return True
        return False
    hashes = json.loads(u["recovery"] or "[]")
    h = security.sha256(code.strip().lower())
    if h in hashes:
        hashes.remove(h)
        db.run("UPDATE users SET recovery=? WHERE id=?", (json.dumps(hashes), u["id"]))
        audit(u["username"], "ui", "auth.recovery_code_used", None, {"remaining": len(hashes)})
        return True
    return False


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(auth.COOKIE)
    if token:
        auth.end_session(token)
    auth.clear_cookie(response, request)
    return {"ok": True}


class SudoIn(BaseModel):
    password: str | None = Field(None, max_length=200)
    code: str | None = Field(None, max_length=20)


@router.post("/auth/sudo")
def do_sudo(body: SudoIn, request: Request, p: Principal = Depends(auth.member)):
    """Ré-authentification avant une action sensible (code TOTP, sinon mot de passe)."""
    if not p.session:
        raise AuthError(403, "not_with_token")
    keys = (f"sudo:{p.user['id']}",)
    if auth.too_many(*keys):
        raise AuthError(429, "too_many_attempts")
    ok = (_check_second_factor(p.user, body.code or "") if p.user["totp_enabled"]
          else bool(body.password) and security.check_password(p.user["pw_hash"], body.password))
    if not ok:
        auth.record_fail(*keys)
        audit(p.name, "ui", "auth.sudo", None, result="refused", ip=auth.client_ip(request))
        raise AuthError(403, "mfa_invalid" if p.user["totp_enabled"] else "bad_credentials")
    until = db.now() + config.SUDO_MIN * 60
    db.run("UPDATE sessions SET sudo_until=? WHERE id=?", (until, p.session["id"]))
    return {"ok": True, "sudo_until": until}


# ==========================================================================
# Profil
# ==========================================================================
class PrefsIn(BaseModel):
    lang: str | None = None
    theme: str | None = None
    density: str | None = None
    accent: str | None = None
    home: str | None = Field(None, max_length=40)


@router.put("/me/prefs")
def set_prefs(body: PrefsIn, p: Principal = Depends(auth.any_session)):
    prefs = json.loads(p.user["prefs"] or "{}")
    for k, choices in PREF_CHOICES.items():
        v = getattr(body, k)
        if v is not None:
            if v not in choices:
                raise AuthError(400, "invalid_value", field=k)
            prefs[k] = v
    if body.home is not None:
        prefs["home"] = body.home
    lang = body.lang if body.lang in LANGS else p.user["lang"]
    db.run("UPDATE users SET prefs=?, lang=? WHERE id=?", (json.dumps(prefs), lang, p.user["id"]))
    return {"ok": True, "prefs": prefs, "lang": lang}


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


@router.post("/me/password")
def change_password(body: PasswordIn, request: Request, p: Principal = Depends(auth.session_only)):
    if not security.check_password(p.user["pw_hash"], body.current):
        raise AuthError(403, "bad_credentials")
    problem = security.password_problem(body.new)
    if problem:
        raise AuthError(400, problem)
    with db.transaction():
        db.run("UPDATE users SET pw_hash=?, pw_version=pw_version+1 WHERE id=?",
               (security.hash_password(body.new), p.user["id"]))
        db.run("DELETE FROM sessions WHERE user_id=? AND id<>?", (p.user["id"], p.session["id"]))
        db.run("UPDATE sessions SET pw_version=pw_version+1 WHERE id=?", (p.session["id"],))
    audit(p.name, "ui", "account.password_change", p.name, ip=auth.client_ip(request))
    return {"ok": True}


# --- Second facteur ----------------------------------------------------------
@router.post("/me/totp/setup")
def totp_setup(p: Principal = Depends(auth.any_session)):
    if not p.session:
        raise AuthError(403, "not_with_token")
    if p.user["totp_enabled"]:
        raise AuthError(409, "mfa_already_enabled")
    secret = security.new_totp_secret()
    db.run("UPDATE users SET totp_secret=? WHERE id=?", (security.encrypt(secret), p.user["id"]))
    uri = security.totp_uri(secret, p.name)
    return {"secret": secret, "uri": uri, "qr_svg": _qr_svg(uri)}


def _qr_svg(text: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


class CodeIn(BaseModel):
    code: str = Field(max_length=20)


@router.post("/me/totp/enable")
def totp_enable(body: CodeIn, request: Request, p: Principal = Depends(auth.any_session)):
    if not p.session or not p.user["totp_secret"] or p.user["totp_enabled"]:
        raise AuthError(409, "mfa_setup_not_started")
    secret = security.decrypt(p.user["totp_secret"])
    step = security.totp_verify(secret, body.code) if secret else None
    if not step:
        raise AuthError(400, "mfa_invalid")
    codes, hashes = security.new_recovery_codes()
    db.run("UPDATE users SET totp_enabled=1, totp_last_step=?, recovery=? WHERE id=?",
           (step, json.dumps(hashes), p.user["id"]))
    db.run("UPDATE sessions SET mfa_ok=1, sudo_until=? WHERE id=?",
           (db.now() + config.SUDO_MIN * 60, p.session["id"]))
    audit(p.name, "ui", "account.mfa_enable", p.name, ip=auth.client_ip(request))
    return {"ok": True, "recovery_codes": codes}


@router.post("/me/totp/disable")
def totp_disable(request: Request, p: Principal = Depends(auth.sudo)):
    if p.is_admin:
        raise AuthError(403, "mfa_mandatory_for_admin")
    db.run("UPDATE users SET totp_enabled=0, totp_secret=NULL, recovery='[]' WHERE id=?", (p.user["id"],))
    audit(p.name, "ui", "account.mfa_disable", p.name, ip=auth.client_ip(request))
    return {"ok": True}


@router.post("/me/recovery-codes")
def regenerate_recovery(request: Request, p: Principal = Depends(auth.sudo)):
    if not p.user["totp_enabled"]:
        raise AuthError(409, "mfa_not_enabled")
    codes, hashes = security.new_recovery_codes()
    db.run("UPDATE users SET recovery=? WHERE id=?", (json.dumps(hashes), p.user["id"]))
    audit(p.name, "ui", "account.recovery_codes", p.name, ip=auth.client_ip(request))
    return {"recovery_codes": codes}


# --- Sessions ------------------------------------------------------------------
@router.get("/me/sessions")
def my_sessions(p: Principal = Depends(auth.session_only)):
    rows = db.q("SELECT id, created, last_seen, expires, remember, ip, ua FROM sessions WHERE user_id=? "
                "ORDER BY last_seen DESC", (p.user["id"],))
    for r in rows:
        r["current"] = r["id"] == p.session["id"]
        r["id"] = r["id"][:16]
    return rows


@router.delete("/me/sessions/{sid}")
def revoke_session(sid: str, p: Principal = Depends(auth.session_only)):
    if len(sid) < 16:
        raise AuthError(400, "invalid_value")
    n = db.run("DELETE FROM sessions WHERE user_id=? AND id LIKE ? AND id<>?",
               (p.user["id"], sid[:16] + "%", p.session["id"]))
    return {"ok": True, "revoked": n}


# --- Jetons d'API -----------------------------------------------------------------
@router.get("/me/tokens")
def my_tokens(p: Principal = Depends(auth.session_only)):
    return db.q("SELECT id, name, created, last_used FROM api_tokens WHERE user_id=? ORDER BY created DESC",
                (p.user["id"],))


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.post("/me/tokens")
def create_token(body: TokenIn, request: Request, p: Principal = Depends(auth.sudo)):
    if db.one("SELECT COUNT(*) AS n FROM api_tokens WHERE user_id=?", (p.user["id"],))["n"] >= 10:
        raise AuthError(409, "too_many_tokens")
    token = security.new_token(auth.TOKEN_PREFIX)
    tid = security.new_code(10)
    db.run("INSERT INTO api_tokens(id, user_id, name, token_hash, created) VALUES(?,?,?,?,?)",
           (tid, p.user["id"], body.name.strip(), security.sha256(token), db.now()))
    audit(p.name, "ui", "token.create", body.name.strip(), ip=auth.client_ip(request))
    return {"id": tid, "token": token}


@router.delete("/me/tokens/{tid}")
def delete_token(tid: str, request: Request, p: Principal = Depends(auth.session_only)):
    n = db.run("DELETE FROM api_tokens WHERE id=? AND user_id=?", (tid, p.user["id"]))
    if n:
        audit(p.name, "ui", "token.delete", tid, ip=auth.client_ip(request))
    return {"ok": True}
