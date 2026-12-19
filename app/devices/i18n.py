"""Traduction anglaise des libellés produits par le moteur d'identification (rédigés en français)."""

import re

EN = {
    # types
    "Ordinateur fixe": "Desktop computer", "Ordinateur portable": "Laptop", "Smartphone": "Smartphone",
    "Tablette": "Tablet", "Imprimante": "Printer", "Console de jeux": "Game console", "Téléviseur": "TV",
    "NAS (stockage)": "NAS (storage)", "Caméra IP": "IP camera", "Téléphone IP": "IP phone",
    "Freebox Player": "Freebox Player", "Freebox HD": "Freebox HD", "Équipement réseau": "Network device",
    "Appareil multimédia": "Media device", "Enceinte connectée": "Smart speaker",
    "Objet connecté (domotique)": "Smart home device", "Serveur": "Server",
    "Clé / boîtier de streaming": "Streaming stick / box", "Autre": "Other", "Inconnu": "Unknown",
    # services (ports)
    "Partage Windows (SMB)": "Windows sharing (SMB)", "Impression (LPD)": "Printing (LPD)",
    "Partage Apple (AFP)": "Apple sharing (AFP)", "Flux vidéo (RTSP)": "Video stream (RTSP)",
    "Impression (IPP)": "Printing (IPP)", "MQTT (domotique)": "MQTT (smart home)",
    "Bureau à distance (RDP)": "Remote desktop (RDP)", "HTTP (DSM / UPnP)": "HTTP (DSM / UPnP)",
    "HTTPS (DSM)": "HTTPS (DSM)", "Tuya (domotique)": "Tuya (smart home)", "ESPHome (API native)": "ESPHome (native API)",
    "Impression directe (JetDirect)": "Direct printing (JetDirect)",
    "Service Apple (iPhone / iPad)": "Apple service (iPhone / iPad)",
    # usages
    "Impression": "Printing", "Flux vidéo (caméra / enregistreur)": "Video stream (camera / recorder)",
    "Diffusion Google Cast": "Google Cast streaming", "Enceinte Sonos": "Sonos speaker",
    "Réception AirPlay": "AirPlay receiver", "Appareil Apple mobile": "Apple mobile device",
    "Partage de fichiers Windows": "Windows file sharing", "Partage de fichiers Apple": "Apple file sharing",
    "Bureau à distance Windows": "Windows remote desktop", "Contrôle à distance (VNC)": "Remote control (VNC)",
    "Interface d'administration (DSM ?)": "Admin interface (DSM?)", "Serveur multimédia Plex": "Plex media server",
    "Serveur multimédia Jellyfin / Emby": "Jellyfin / Emby media server",
    "Domotique Home Assistant": "Home Assistant smart home", "Domotique (MQTT)": "Smart home (MQTT)",
    "Objet connecté Tuya": "Tuya device", "Serveur DNS": "DNS server", "Accès à distance SSH": "SSH remote access",
    "Lecture multimédia (UPnP / DLNA)": "Media playback (UPnP / DLNA)", "Serveur multimédia (DLNA)": "Media server (DLNA)",
    "Routeur": "Router", "Réception AirPlay (vidéo)": "AirPlay receiver (video)",
    "Réception AirPlay (audio)": "AirPlay receiver (audio)", "Numérisation": "Scanning",
    "Partage de fichiers": "File sharing", "Accessoire HomeKit": "HomeKit accessory", "Objet Matter": "Matter device",
    "Lecture Spotify Connect": "Spotify Connect playback", "Appareil Apple": "Apple device",
    "Concentrateur Apple": "Apple hub", "Module ESPHome": "ESPHome module", "Pont Philips Hue": "Philips Hue bridge",
    "Accès SSH": "SSH access", "Accès SFTP": "SFTP access", "Ordinateur": "Computer",
    "Sauvegarde Time Machine": "Time Machine backup", "Partage de musique": "Music sharing",
    "Appareil Amazon": "Amazon device",
    # sources de noms, systèmes, connexion
    "NetBIOS (Windows)": "NetBIOS (Windows)", "mDNS (Bonjour)": "mDNS (Bonjour)", "NetBIOS (sondage)": "NetBIOS (probe)",
    "mDNS (sondage)": "mDNS (probe)", "service mDNS": "mDNS service", "WSD (Windows)": "WSD (Windows)",
    "Linux embarqué": "Embedded Linux", "Windows (ou partage Samba)": "Windows (or Samba share)",
    "Micro-contrôleur ESP (domotique)": "ESP microcontroller (smart home)", "Filaire / non déterminé": "Wired / undetermined",
    # raisons du type
    "type déclaré dans Freebox OS": "type declared in Freebox OS", "nom de l'appareil": "device name",
    "fabricant": "vendor", "description UPnP": "UPnP description", "page d'administration Synology": "Synology admin page",
    "page d'administration QNAP": "QNAP admin page", "page web d'imprimante": "printer web page",
    "page web de caméra": "camera web page", "pont Philips Hue": "Philips Hue bridge", "module Shelly": "Shelly module",
    # risques
    "Telnet ouvert : accès d'administration non chiffré, cible n°1 des botnets.":
        "Telnet open: unencrypted admin access, the top target of botnets.",
    "FTP ouvert : mots de passe transmis en clair.": "FTP open: passwords sent in clear text.",
    "VNC ouvert : vérifiez qu'un mot de passe fort est exigé.": "VNC open: make sure a strong password is required.",
    "Bureau à distance actif.": "Remote desktop enabled.",
    "MQTT sans chiffrement : vérifiez qu'une authentification est exigée.":
        "Unencrypted MQTT: make sure authentication is required.",
    "Flux vidéo RTSP accessible : vérifiez le mot de passe de la caméra.":
        "RTSP video stream reachable: check the camera password.",
    "Interface d'administration web sans HTTPS.": "Web admin interface without HTTPS.",
    "Adresse MAC privée (aléatoire) : fabricant masqué, l'adresse peut changer selon le réseau ou dans le temps.":
        "Private (random) MAC address: vendor hidden, the address can change per network or over time.",
    # confiance
    "élevée": "high", "moyenne": "medium", "faible": "low",
}
PREFIXES = [("Serveur web (port", "Web server (port"), ("Micrologiciel Shelly", "Shelly firmware"),
            ("Micrologiciel", "Firmware"), ("Certificat TLS", "TLS certificate"), ("port ", "port "),
            ("service mDNS ", "mDNS service ")]
SEV = {"ÉLEVÉ": "high", "MOYEN": "medium", "INFO": "info", "CRITIQUE": "critical"}


def tr(s, lang):
    if lang != "en" or not isinstance(s, str):
        return s
    if s in EN:
        return EN[s]
    for fr, en in PREFIXES:
        if s.startswith(fr):
            return en + s[len(fr):]
    m = re.match(r"^Linux \((.+)\)$", s)
    if m:
        return f"Linux ({m.group(1)})"
    return s


def localize(p, lang):
    """Convertit la gravité des risques en codes et traduit les libellés en anglais si besoin."""
    p = dict(p)
    p["risks"] = [{"sev": SEV.get(r["sev"], "info"), "text": tr(r["text"], lang)} for r in p.get("risks", [])]
    if lang != "en":
        return p
    for k in ("type_label", "type_confidence", "os", "connection"):
        p[k] = tr(p.get(k), lang)
    p["type_reasons"] = [tr(x, lang) for x in p.get("type_reasons", [])]
    p["usages"] = [tr(x, lang) for x in p.get("usages", [])]
    p["versions"] = [tr(x, lang).replace(" : ", ": ") for x in p.get("versions", [])]
    p["names"] = [{**n, "source": tr(n["source"], lang)} for n in p.get("names", [])]
    p["services"] = [{**s, "service": tr(s.get("service"), lang)} for s in p.get("services", [])]
    return p


def kind(identity, lang):
    """Résumé court « Type · Système » traduit."""
    if lang != "en" or not identity:
        return identity.get("kind") if identity else None
    parts = [tr(x.strip(), lang) for x in (identity.get("kind") or "").split("·")]
    return " · ".join(p for p in parts if p) or None
