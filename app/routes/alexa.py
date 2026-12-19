"""API Alexa : liaison de compte (OAuth), commandes relayées par la fonction Lambda, réglages."""

import base64
import hmac
from pathlib import Path
import logging
from urllib.parse import parse_qs, urlencode, quote, unquote_plus

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..alexa import oauth, smarthome
from ..auth import AuthError, Principal

router = APIRouter(prefix="/api/alexa")
LAMBDA_FILE = Path(__file__).resolve().parent.parent / "alexa" / "lambda_function.py"   # copié dans l image
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
log = logging.getLogger("uvicorn.error")


def _ip(request):
    return auth.client_ip(request)


# ------------------------------------------------------------------ OAuth : appelé par l'application Alexa
@router.get("/oauth/authorize")
def authorize(request: Request, client_id: str = "", redirect_uri: str = "", state: str = "", response_type: str = "code"):
    if client_id != oauth.CLIENT_ID or response_type != "code" or not oauth.redirect_ok(redirect_uri) or not oauth.client_secret():
        return HTMLResponse("<h1>Demande refusée</h1><p>Liaison Alexa mal configurée (identifiant client ou adresse de retour).</p>",
                            status_code=400)
    prefix = (request.headers.get("x-forwarded-prefix") or "").rstrip("/")
    q = urlencode({"redirect_uri": redirect_uri, "state": state[:4096]}, quote_via=quote)
    return RedirectResponse(f"{prefix}/#/alexa-link?{q}", status_code=302)


class ApproveIn(BaseModel):
    redirect_uri: str = Field(max_length=1000)
    state: str = Field("", max_length=4096)   # le state d'Amazon dépasse 1 000 caractères


@router.post("/oauth/approve")
def approve(body: ApproveIn, request: Request, p: Principal = Depends(auth.member)):
    if p.session is None:
        raise AuthError(403, "session_required")
    if not oauth.redirect_ok(body.redirect_uri) or not oauth.client_secret():
        raise AuthError(400, "alexa_bad_redirect")
    code = oauth.new_code(p.user["id"], body.redirect_uri)
    events.audit(p.name, p.via, "alexa.link", None, ip=_ip(request))
    events.publish("alexa.linked", {"by": p.name}, "notice")
    sep = "&" if "?" in body.redirect_uri else "?"
    return {"redirect": body.redirect_uri + sep + urlencode({"state": body.state, "code": code})}


@router.post("/oauth/token")
async def token(request: Request):
    ip = _ip(request)
    if auth.too_many(f"alexa-token:{ip}"):
        return JSONResponse({"error": "slow_down"}, status_code=429, headers=NO_STORE)
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    cid, sec = form.get("client_id"), form.get("client_secret")
    authz = request.headers.get("authorization", "")
    if authz.lower().startswith("basic "):
        try:
            cid, _, sec = base64.b64decode(authz[6:].strip()).decode("utf-8").partition(":")
            cid, sec = unquote_plus(cid), unquote_plus(sec)      # RFC 6749 §2.3.1 : encodés avant le Basic
        except (ValueError, UnicodeDecodeError):
            cid = sec = None
    if not oauth.check_client(cid, sec):
        exp = oauth.client_secret() or ""
        log.warning("alexa token refusé : basic=%s id_ok=%s secret_reçu=%d car. (attendu %d), début_ok=%s, grant=%s",
                    authz.lower().startswith("basic "), cid == oauth.CLIENT_ID, len(sec or ""), len(exp),
                    bool(sec) and (sec or "")[:4] == exp[:4], form.get("grant_type"))
        auth.record_fail(f"alexa-token:{ip}")
        return JSONResponse({"error": "invalid_client"}, status_code=401, headers=NO_STORE)
    gt = form.get("grant_type")
    if gt == "authorization_code":
        tok = oauth.exchange_code(form.get("code"), form.get("redirect_uri"))
    elif gt == "refresh_token":
        tok = oauth.refresh(form.get("refresh_token"))
    else:
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400, headers=NO_STORE)
    if not tok:
        log.warning("alexa token refusé : code ou jeton invalide/expiré (grant=%s, redirect=%s)", gt, form.get("redirect_uri"))
        auth.record_fail(f"alexa-token:{ip}")
        return JSONResponse({"error": "invalid_grant"}, status_code=400, headers=NO_STORE)
    return JSONResponse(tok, headers=NO_STORE)


# ------------------------------------------------------------------ commandes : appelé par la fonction Lambda
@router.post("/directive")
async def directive(request: Request):
    ip = _ip(request)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(smarthome.error({}, "INVALID_DIRECTIVE", "bad json"))
    if auth.too_many(f"alexa-dir:{ip}"):
        return JSONResponse(smarthome.error(body.get("directive"), "INVALID_AUTHORIZATION_CREDENTIAL", "too many failures"))
    exp = oauth.lambda_secret()
    ok = bool(exp) and hmac.compare_digest(request.headers.get("x-hg-lambda-secret", ""), exp)
    res = await smarthome.handle(request.app, body, ok)
    if res["event"]["header"]["name"] == "ErrorResponse" and res["event"]["payload"]["type"] == "INVALID_AUTHORIZATION_CREDENTIAL":
        auth.record_fail(f"alexa-dir:{ip}")
        sent = request.headers.get("x-hg-lambda-secret")
        if ok or sent:              # sans en-tête : pas notre fonction Lambda (robot quelconque), on ne s'en inquiète pas
            db.set_setting("alexa_auth_fail", {"ts": db.now(), "reason": "token" if ok else "lambda"})
    return JSONResponse(res)


# ------------------------------------------------------------------ réglages (administrateur)
@router.get("")
def alexa_state(p: Principal = Depends(auth.admin)):
    from ..home import tuya_store
    st = smarthome.settings()
    return {"client_id": oauth.CLIENT_ID, "configured": bool(oauth.client_secret()), "links": oauth.links(),
            "last": db.get_setting("alexa_last"), "exclude": st["exclude"], "scenes": st["scenes"],
            "devices": [{"id": d["id"], "name": tuya_store.display_name(d), "channels": len(tuya_store.switch_points(d))}
                        for d in tuya_store.all_devices() if d["key_enc"]],
            "endpoints": len(smarthome.endpoints())}


@router.post("/credentials")
def credentials(request: Request, p: Principal = Depends(auth.sudo_admin)):
    sec, lam = oauth.new_credentials()
    oauth.unlink()                                   # nouveaux identifiants : les anciennes liaisons ne valent plus
    events.audit(p.name, p.via, "alexa.credentials", None, ip=_ip(request))
    return {"client_id": oauth.CLIENT_ID, "client_secret": sec, "lambda_secret": lam}


@router.get("/secrets")
def secrets(p: Principal = Depends(auth.sudo_admin)):
    if not oauth.client_secret():
        raise AuthError(404, "not_found")
    return {"client_id": oauth.CLIENT_ID, "client_secret": oauth.client_secret(), "lambda_secret": oauth.lambda_secret()}


class AlexaSettings(BaseModel):
    exclude: list[str] = []
    scenes: bool = True


@router.put("/settings")
def alexa_settings(body: AlexaSettings, request: Request, p: Principal = Depends(auth.admin)):
    db.set_setting("alexa", {"exclude": body.exclude[:200], "scenes": body.scenes})
    events.audit(p.name, p.via, "alexa.settings", None, body.model_dump(), ip=_ip(request))
    return {"ok": True, "endpoints": len(smarthome.endpoints())}


@router.delete("/links/{user_id}")
def unlink(user_id: int, request: Request, p: Principal = Depends(auth.admin)):
    oauth.unlink(user_id)
    events.audit(p.name, p.via, "alexa.unlink", str(user_id), ip=_ip(request))
    return {"ok": True}


@router.get("/lambda")
def lambda_file(p: Principal = Depends(auth.admin)):
    return {"filename": "lambda_function.py", "content": LAMBDA_FILE.read_text(encoding="utf-8")}
