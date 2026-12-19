"""Gestion des comptes (administrateurs) et journal d'audit."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from .. import auth, db, security
from ..auth import AuthError, Principal
from ..events import audit, audit_log

router = APIRouter(prefix="/api")


@router.get("/accounts")
def accounts(p: Principal = Depends(auth.admin)):
    users = db.q("SELECT id, username, role, lang, totp_enabled, created, last_login FROM users ORDER BY username")
    for u in users:
        u["mfa_enabled"] = bool(u.pop("totp_enabled"))
        u["self"] = u["id"] == p.user["id"]
    invites = db.q("SELECT substr(code_hash,1,8) AS id, role, created, expires FROM invites "
                   "WHERE used_by IS NULL AND expires>=? ORDER BY created DESC", (db.now(),))
    return {"users": users, "invites": invites}


class InviteIn(BaseModel):
    role: str = "member"


@router.post("/accounts/invite")
def invite(body: InviteIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    if body.role not in ("admin", "member"):
        raise AuthError(400, "invalid_value", field="role")
    code = security.new_code(8)
    expires = db.now() + auth.INVITE_TTL
    db.run("INSERT INTO invites(code_hash, role, created_by, created, expires) VALUES(?,?,?,?,?)",
           (security.sha256(code), body.role, p.user["id"], db.now(), expires))
    audit(p.name, "ui", "account.invite", None, {"role": body.role}, ip=auth.client_ip(request))
    return {"code": code, "role": body.role, "expires": expires}


@router.delete("/accounts/invites")
def clear_invites(request: Request, p: Principal = Depends(auth.admin)):
    n = db.run("DELETE FROM invites WHERE used_by IS NULL")
    audit(p.name, "ui", "account.invites_clear", None, {"count": n}, ip=auth.client_ip(request))
    return {"ok": True, "deleted": n}


class RoleIn(BaseModel):
    role: str


@router.put("/accounts/{uid}/role")
def set_role(uid: int, body: RoleIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    u = auth.user_by_id(uid)
    if not u:
        raise AuthError(404, "not_found")
    if body.role not in ("admin", "member"):
        raise AuthError(400, "invalid_value", field="role")
    if u["role"] == "admin" and body.role == "member" and auth.admin_count() <= 1:
        raise AuthError(409, "last_admin")
    db.run("UPDATE users SET role=? WHERE id=?", (body.role, uid))
    audit(p.name, "ui", "account.role", u["username"], {"from": u["role"], "to": body.role},
          ip=auth.client_ip(request))
    return {"ok": True}


@router.post("/accounts/{uid}/reset-mfa")
def reset_mfa(uid: int, request: Request, p: Principal = Depends(auth.sudo_admin)):
    u = auth.user_by_id(uid)
    if not u:
        raise AuthError(404, "not_found")
    if uid == p.user["id"]:
        raise AuthError(409, "not_on_self")
    with db.transaction():
        db.run("UPDATE users SET totp_enabled=0, totp_secret=NULL, recovery='[]' WHERE id=?", (uid,))
        db.run("DELETE FROM sessions WHERE user_id=?", (uid,))
    audit(p.name, "ui", "account.mfa_reset", u["username"], ip=auth.client_ip(request))
    return {"ok": True}


@router.delete("/accounts/{uid}")
def delete_account(uid: int, request: Request, p: Principal = Depends(auth.sudo_admin)):
    u = auth.user_by_id(uid)
    if not u:
        raise AuthError(404, "not_found")
    if uid == p.user["id"]:
        raise AuthError(409, "not_on_self")
    if u["role"] == "admin" and auth.admin_count() <= 1:
        raise AuthError(409, "last_admin")
    db.run("DELETE FROM users WHERE id=?", (uid,))
    audit(p.name, "ui", "account.delete", u["username"], ip=auth.client_ip(request))
    return {"ok": True}


@router.get("/audit")
def audit_entries(before: int | None = None, limit: int = 100, p: Principal = Depends(auth.admin)):
    return audit_log(limit, before)
