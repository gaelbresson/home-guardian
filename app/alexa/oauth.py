"""Liaison de compte Alexa (OAuth 2.0, « authorization code »).

Amazon ouvre /api/alexa/oauth/authorize dans l'application Alexa : la personne se connecte à
home-guardian (mot de passe + second facteur), puis accepte. Amazon échange ensuite le code contre
un jeton (POST /api/alexa/oauth/token, identifiants client en HTTP Basic). Ces jetons ne servent
qu'aux commandes Alexa : ils n'ouvrent pas l'API de home-guardian.
"""

import hmac
import time
from urllib.parse import urlparse

from .. import db, security

CLIENT_ID = "home-guardian-alexa"
CODE_TTL = 300
ACCESS_TTL = 3600
# Adresses de retour d'Amazon pour la liaison de compte (Amérique, Europe, Asie)
REDIRECT_HOSTS = {"pitangui.amazon.com", "layla.amazon.com", "alexa.amazon.co.jp"}


def client_secret():
    return security.get_secret("alexa_client_secret")


def lambda_secret():
    return security.get_secret("alexa_lambda_secret")


def new_credentials():
    sec, lam = security.new_token(), security.new_token()
    security.set_secret("alexa_client_secret", sec)
    security.set_secret("alexa_lambda_secret", lam)
    return sec, lam


def redirect_ok(uri):
    try:
        u = urlparse(uri)
    except ValueError:
        return False
    return u.scheme == "https" and u.hostname in REDIRECT_HOSTS and u.path.startswith("/api/skill/link/")


def check_client(cid, sec):
    exp = client_secret()
    return bool(exp) and cid == CLIENT_ID and hmac.compare_digest(str(sec or ""), exp)


def new_code(user_id, redirect_uri):
    code = security.new_token()
    db.run("DELETE FROM alexa_codes WHERE expires<?", (db.now(),))
    db.run("INSERT INTO alexa_codes(code_hash, user_id, redirect_uri, expires) VALUES(?,?,?,?)",
           (security.sha256(code), user_id, redirect_uri, db.now() + CODE_TTL))
    return code


def _issue(user_id):
    acc, ref = security.new_token(), security.new_token()
    db.run("INSERT INTO alexa_tokens(user_id, access_hash, refresh_hash, access_expires, created) VALUES(?,?,?,?,?)",
           (user_id, security.sha256(acc), security.sha256(ref), db.now() + ACCESS_TTL, db.now()))
    return {"access_token": acc, "refresh_token": ref, "token_type": "bearer", "expires_in": ACCESS_TTL}


def exchange_code(code, redirect_uri):
    h = security.sha256(code or "")
    r = db.one("SELECT * FROM alexa_codes WHERE code_hash=?", (h,))
    db.run("DELETE FROM alexa_codes WHERE code_hash=?", (h,))          # usage unique
    if not r or r["expires"] < db.now() or (redirect_uri and redirect_uri != r["redirect_uri"]):
        return None
    return _issue(r["user_id"])


def refresh(token):
    h = security.sha256(token or "")
    r = db.one("SELECT * FROM alexa_tokens WHERE refresh_hash=?", (h,))
    if not r:
        return None
    db.run("DELETE FROM alexa_tokens WHERE id=?", (r["id"],))           # rotation du jeton de rafraîchissement
    return _issue(r["user_id"])


def user_for(access_token):
    r = db.one("SELECT t.id, t.access_expires, u.* FROM alexa_tokens t JOIN users u ON u.id=t.user_id WHERE t.access_hash=?",
               (security.sha256(access_token or ""),))
    if not r or r["access_expires"] < db.now():
        return None
    db.run("UPDATE alexa_tokens SET last_used=? WHERE access_hash=?", (db.now(), security.sha256(access_token)))
    return r


def links():
    return db.q("SELECT u.username, MIN(t.created) AS created, MAX(t.last_used) AS last_used, t.user_id FROM alexa_tokens t "
                "JOIN users u ON u.id=t.user_id GROUP BY t.user_id ORDER BY u.username")


def unlink(user_id=None):
    if user_id is None:
        db.run("DELETE FROM alexa_tokens")
    else:
        db.run("DELETE FROM alexa_tokens WHERE user_id=?", (user_id,))
