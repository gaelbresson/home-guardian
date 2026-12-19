"""Configuration lue dans l'environnement (fichier .env du conteneur)."""

import os
from pathlib import Path

VERSION = "0.1.0"


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


DATA_DIR = Path(os.environ.get("HG_DATA", "/data"))
DB_PATH = DATA_DIR / "home-guardian.db"

# Clé maître (Fernet, base64 urlsafe 32 octets) : chiffre les secrets stockés en base.
# Fournie hors du volume de données (fichier .env), jamais écrite dans /data.
MASTER_KEY = os.environ.get("HG_MASTER_KEY", "").strip()

FREEBOX_URL = os.environ.get("HG_FREEBOX_URL", "http://192.168.1.254").rstrip("/")
DEVICE_NAME = os.environ.get("HG_DEVICE_NAME", "home-guardian")
LAN_SUBNET = os.environ.get("HG_LAN_SUBNET", "192.168.1.0/24")
HOST_IP = os.environ.get("HG_HOST_IP", "")

# Cookies « Secure » : auto = suivre le schéma annoncé par le frontal (X-Forwarded-Proto)
COOKIE_SECURE = os.environ.get("HG_COOKIE_SECURE", "auto").strip().lower()
SESSION_IDLE_MIN = int(os.environ.get("HG_SESSION_IDLE_MINUTES", "120"))
SESSION_MAX_H = int(os.environ.get("HG_SESSION_MAX_HOURS", "336"))   # 14 jours avec « rester connecté »
SUDO_MIN = int(os.environ.get("HG_SUDO_MINUTES", "10"))               # validité d'une ré-authentification
TRUSTED_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("HG_TRUSTED_ORIGINS", "").split(",") if o.strip()]

DEFAULT_LANG = os.environ.get("HG_DEFAULT_LANG", "fr")
LOG_LEVEL = os.environ.get("HG_LOG_LEVEL", "INFO").upper()
TESTING = _bool("HG_TESTING")
