"""Relais AWS Lambda de la skill Alexa privée « home-guardian ».

Amazon impose une fonction Lambda pour les skills « maison connectée ». Celle-ci ne fait que
transmettre chaque commande à home-guardian (à travers votre frontal) et renvoyer sa réponse.
Aucune dépendance : bibliothèque standard de Python 3.12.

Variables d'environnement à définir dans la console AWS :
    HG_URL            adresse publique de home-guardian, ex. https://example.com/home-guardian
    HG_LAMBDA_SECRET  secret du relais affiché dans home-guardian (Réglages › Alexa)
"""

import json
import os
import urllib.error
import urllib.request
import uuid

URL = os.environ.get("HG_URL", "").rstrip("/") + "/api/alexa/directive"
SECRET = os.environ.get("HG_LAMBDA_SECRET", "")


def _error(event, kind, message):
    d = (event or {}).get("directive") or {}
    h = d.get("header") or {}
    header = {"namespace": "Alexa", "name": "ErrorResponse", "messageId": str(uuid.uuid4()), "payloadVersion": "3"}
    if h.get("correlationToken"):
        header["correlationToken"] = h["correlationToken"]
    ev = {"header": header, "payload": {"type": kind, "message": message}}
    if (d.get("endpoint") or {}).get("endpointId"):
        ev["endpoint"] = {"endpointId": d["endpoint"]["endpointId"]}
    return {"event": ev}


def lambda_handler(event, context):
    if not URL.startswith("https://") or not SECRET:
        return _error(event, "INTERNAL_ERROR", "HG_URL ou HG_LAMBDA_SECRET manquant")
    req = urllib.request.Request(URL, data=json.dumps(event).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "X-HG-Lambda-Secret": SECRET,
                                          "User-Agent": "home-guardian-alexa-relay/1"})
    try:
        with urllib.request.urlopen(req, timeout=6.5) as r:        # Alexa attend une réponse en moins de 8 s
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return _error(event, "INTERNAL_ERROR", f"home-guardian a répondu {e.code}")
    except Exception as e:
        return _error(event, "ENDPOINT_UNREACHABLE", f"home-guardian injoignable ({type(e).__name__})")
