"""Primitives de sécurité : mots de passe, TOTP, chiffrement des secrets, jetons."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

from cryptography.fernet import Fernet, InvalidToken

from . import config, db

# ==========================================================================
# Mots de passe
# ==========================================================================
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1


def hash_password(password: str) -> str:
    """Format compatible Werkzeug (« scrypt:N:r:p$sel$empreinte »), comme home-hub."""
    salt = secrets.token_urlsafe(12)
    h = hashlib.scrypt(password.encode(), salt=salt.encode(), n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                       maxmem=132 * SCRYPT_N * SCRYPT_R * SCRYPT_P, dklen=64).hex()
    return f"scrypt:{SCRYPT_N}:{SCRYPT_R}:{SCRYPT_P}${salt}${h}"


def check_password(stored: str, password: str) -> bool:
    """Vérifie les formats Werkzeug scrypt et pbkdf2 (comptes repris de home-hub)."""
    try:
        method, salt, expected = stored.split("$", 2)
        parts = method.split(":")
        if parts[0] == "scrypt":
            n, r, p = (int(x) for x in parts[1:4]) if len(parts) >= 4 else (2 ** 15, 8, 1)
            got = hashlib.scrypt(password.encode(), salt=salt.encode(), n=n, r=r, p=p,
                                 maxmem=132 * n * r * p, dklen=64).hex()
        elif parts[0] == "pbkdf2":
            algo = parts[1] if len(parts) > 1 else "sha256"
            rounds = int(parts[2]) if len(parts) > 2 else 600000
            got = hashlib.pbkdf2_hmac(algo, password.encode(), salt.encode(), rounds).hex()
        else:
            return False
        return hmac.compare_digest(got, expected)
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    """Code d'erreur (traduit par l'interface) ou None."""
    if len(password) < 10:
        return "password_too_short"
    if password.lower() in ("motdepasse", "password", "azertyuiop", "1234567890"):
        return "password_too_common"
    return None


# ==========================================================================
# Secrets chiffrés au repos (clé maître hors du volume)
# ==========================================================================
_fernet: Fernet | None = None


def fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        if not config.MASTER_KEY:
            raise RuntimeError("HG_MASTER_KEY manquante")
        _fernet = Fernet(config.MASTER_KEY.encode())
    return _fernet


def encrypt(value: str) -> str:
    return fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str | None:
    try:
        return fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def set_secret(name: str, value: str | None):
    if value is None:
        db.run("DELETE FROM secrets WHERE name=?", (name,))
    else:
        db.run("INSERT INTO secrets(name, value, updated) VALUES(?,?,?) "
               "ON CONFLICT(name) DO UPDATE SET value=excluded.value, updated=excluded.updated",
               (name, encrypt(value), db.now()))


def get_secret(name: str) -> str | None:
    r = db.one("SELECT value FROM secrets WHERE name=?", (name,))
    return decrypt(r["value"]) if r else None


def master_key_check():
    """Vérifie au démarrage que la clé maître déchiffre bien les secrets déjà stockés."""
    canary = db.get_setting("master_key_canary")
    if canary is None:
        db.set_setting("master_key_canary", encrypt("home-guardian"))
        return True
    return decrypt(canary) == "home-guardian"


# ==========================================================================
# TOTP (RFC 6238, 30 s, 6 chiffres, SHA-1 : compatible toutes les applis)
# ==========================================================================
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_now(secret_b32: str, at: float | None = None) -> str:
    return _hotp(secret_b32, int((at or time.time()) // 30))


def totp_verify(secret_b32: str, code: str, last_step: int = 0, window: int = 1) -> int | None:
    """Renvoie le pas accepté (à mémoriser contre le rejeu) ou None."""
    code = "".join(c for c in str(code) if c.isdigit())
    if len(code) != 6:
        return None
    step = int(time.time() // 30)
    for s in range(step - window, step + window + 1):
        if s > last_step and hmac.compare_digest(_hotp(secret_b32, s), code):
            return s
    return None


def totp_uri(secret_b32: str, username: str) -> str:
    label = urllib.parse.quote(f"home-guardian:{username}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer=home-guardian&digits=6&period=30"


def new_recovery_codes(n=8):
    codes = ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]
    return codes, [sha256(c) for c in codes]


# ==========================================================================
# Jetons
# ==========================================================================
def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token(prefix="") -> str:
    return prefix + secrets.token_urlsafe(32)


def new_code(length=8) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sans 0/O, 1/I
    return "".join(secrets.choice(alphabet) for _ in range(length))
