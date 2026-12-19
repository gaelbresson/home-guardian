"""Textes du bilan réseau, en français et en anglais.

Un constat est enregistré sous forme de code + valeurs ; il est rédigé au moment de l'affichage,
dans la langue du compte. Chaque entrée : (titre, détail, conseil). Les valeurs nommées *_dur sont
des durées en secondes, *_list des listes.
"""

T = {
    # ------------------------------------------------------------------ Internet
    "inet_up": {
        "fr": ("Connexion Internet active", "{media} {type}, ligne {down} Gbit/s descendant / {up} Mbit/s montant, IPv4 publique {ipv4}", ""),
        "en": ("Internet connection is up", "{media} {type}, line rate {down} Gbit/s down / {up} Mbit/s up, public IPv4 {ipv4}", "")},
    "inet_down": {
        "fr": ("Connexion Internet coupée", "état : {state}", "Vérifiez la fibre et le module SFP à l'arrière du Freebox Server, puis la page d'état de Freebox OS."),
        "en": ("Internet connection is down", "state: {state}", "Check the fibre cable and the SFP module at the back of the Freebox Server, then the status page in Freebox OS.")},
    "fibre_bad": {
        "fr": ("Signal fibre hors limites", "puissance reçue {rx} dBm, émise {tx} dBm ({model})", "Nettoyez le connecteur de la fibre ou demandez à Free de vérifier la ligne (normal : −8 à −27 dBm)."),
        "en": ("Fibre signal out of range", "optical power received {rx} dBm, sent {tx} dBm ({model})", "Clean the fibre connector or ask Free to check the line (normal: −8 to −27 dBm).")},
    "fibre_low": {
        "fr": ("Signal fibre faible", "puissance reçue {rx} dBm, émise {tx} dBm ({model})", "Ça fonctionne, mais près de la limite : vérifiez que la fibre n'est pas pliée."),
        "en": ("Fibre signal is low", "optical power received {rx} dBm, sent {tx} dBm ({model})", "Still works, but close to the limit: check that the fibre cable is not bent.")},
    "fibre_ok": {
        "fr": ("Signal fibre correct", "puissance reçue {rx} dBm, émise {tx} dBm ({model})", ""),
        "en": ("Fibre signal is good", "optical power received {rx} dBm, sent {tx} dBm ({model})", "")},
    "drops": {
        "fr": ("{n} coupure(s) de ligne sur 7 jours", "ligne active depuis {up_dur}", "Des coupures répétées viennent de la ligne ou de coupures de courant ; le support Free peut consulter l'historique."),
        "en": ("{n} line drop(s) in the last 7 days", "line up for {up_dur}", "Repeated drops come from the fibre line or power cuts; Free support can read the line history.")},
    "no_drops": {
        "fr": ("Aucune coupure de ligne sur 7 jours", "ligne active depuis {up_dur}", ""),
        "en": ("No line drop in the last 7 days", "line up for {up_dur}", "")},
    "box_link_ok": {
        "fr": ("Lien correct entre home-guardian et la Freebox", "{how} : moyenne {avg} ms, p95 {p95} ms, pertes {loss} %", ""),
        "en": ("Good link from home-guardian to the Freebox", "{how}: avg {avg} ms, p95 {p95} ms, loss {loss}%", "")},
    "box_link_weak": {
        "fr": ("Lien faible entre home-guardian et la Freebox", "{how} : moyenne {avg} ms, p95 {p95} ms, pertes {loss} %", "Le PC qui héberge home-guardian passe sans doute par le Wi-Fi : un câble rendrait toutes les mesures plus fiables."),
        "en": ("Weak link from home-guardian to the Freebox", "{how}: avg {avg} ms, p95 {p95} ms, loss {loss}%", "The PC hosting home-guardian is probably on Wi-Fi: a cable would make every measurement more reliable.")},
    "inet_loss": {
        "fr": ("Pertes de paquets vers Internet", "Cloudflare {cf} ms, Google {gg} ms, pertes {loss} %", ""),
        "en": ("Packet loss to the internet", "Cloudflare {cf} ms, Google {gg} ms, loss {loss}%", "")},
    "inet_latency_high": {
        "fr": ("Latence Internet élevée", "Cloudflare {cf} ms, Google {gg} ms, pertes {loss} %", "Sur la fibre, la latence vers les grands serveurs est normalement sous 15 ms après la box."),
        "en": ("High internet latency", "Cloudflare {cf} ms, Google {gg} ms, loss {loss}%", "Fibre latency to big servers is normally under 15 ms after the box.")},
    "inet_latency_ok": {
        "fr": ("Latence Internet correcte", "Cloudflare {cf} ms, Google {gg} ms, pertes {loss} %", ""),
        "en": ("Internet latency is good", "Cloudflare {cf} ms, Google {gg} ms, loss {loss}%", "")},
    "inet_no_ping": {
        "fr": ("Les serveurs Internet ne répondent pas", "aucune réponse de 1.1.1.1 ni de 8.8.8.8", ""),
        "en": ("Internet servers do not answer", "no reply from 1.1.1.1 nor 8.8.8.8", "")},
    "dns_ok": {
        "fr": ("Résolution des noms (DNS) correcte", "{list} (DNS distribués : {servers})", ""),
        "en": ("DNS resolution works", "{list} (DNS handed out: {servers})", "")},
    "dns_slow": {
        "fr": ("Résolution des noms (DNS) lente", "{list} (DNS distribués : {servers})", "Redémarrez la Freebox, ou vérifiez les DNS dans Freebox OS › DHCP."),
        "en": ("DNS resolution is slow", "{list} (DNS handed out: {servers})", "Restart the Freebox, or check the DNS in Freebox OS › DHCP.")},
    "dns_fail": {
        "fr": ("La résolution des noms (DNS) échoue", "{list}", "Les sites ne s'ouvrent plus par leur nom. Redémarrez la Freebox ou vérifiez les DNS dans Freebox OS › DHCP."),
        "en": ("DNS resolution fails", "{list}", "Websites won't open by name. Restart the Freebox or check the DNS in Freebox OS › DHCP.")},
    "https_ok": {
        "fr": ("Les sites sécurisés (HTTPS) s'ouvrent", "{list}", ""),
        "en": ("Secure websites (HTTPS) open", "{list}", "")},
    "https_fail": {
        "fr": ("Certains sites HTTPS échouent", "{list}", ""),
        "en": ("Some HTTPS sites fail", "{list}", "")},
    "ipv6_on": {
        "fr": ("IPv6 activé", "adresse de la box {addr}", ""),
        "en": ("IPv6 is enabled", "box address {addr}", "")},
    "ipv6_off": {
        "fr": ("IPv6 désactivé", "", "Pas indispensable, mais l'activer (Freebox OS › Paramètres › IPv6) améliore certains services."),
        "en": ("IPv6 is disabled", "", "Not required, but enabling it in Freebox OS › Settings › IPv6 can improve some services.")},
    "speed_fail": {
        "fr": ("Mesure de débit impossible", "le fichier de test de Free n'a pas pu être lu", ""),
        "en": ("Download test failed", "could not read Free's test file", "")},
    "speed_ok": {
        "fr": ("Débit descendant", "{mbps} Mbit/s pendant 6 s depuis le serveur de test de Free, ligne à {line} Mbit/s.{via}", ""),
        "en": ("Download speed", "{mbps} Mbit/s for 6 s from Free's test server, line rate {line} Mbit/s.{via}", "")},
    "speed_low": {
        "fr": ("Débit descendant faible", "{mbps} Mbit/s pendant 6 s, ligne à {line} Mbit/s.{via}", ""),
        "en": ("Low download speed", "{mbps} Mbit/s for 6 s, line rate {line} Mbit/s.{via}", "")},
    "speed_wifi_limited": {
        "fr": ("Débit limité par le Wi-Fi du PC", "{mbps} Mbit/s pendant 6 s, ligne à {line} Mbit/s.{via}", "La fibre n'est pas en cause : c'est le lien Wi-Fi du PC qui mesure. Un appareil câblé verrait le vrai débit."),
        "en": ("Download speed limited by the PC's Wi-Fi", "{mbps} Mbit/s for 6 s, line rate {line} Mbit/s.{via}", "The fibre is not the bottleneck: the measuring PC's Wi-Fi link is. A wired device would see the real line speed.")},
    "via_wifi": {
        "fr": (" Le PC est en Wi-Fi via {via}, à {signal} dBm (lien {phy} Mbit/s).", "", ""),
        "en": (" This PC is on Wi-Fi via the {via} at {signal} dBm (link {phy} Mbit/s).", "", "")},

    # ------------------------------------------------------------------ versions (Freebox, répéteurs, Players)
    "fw_ok": {
        "fr": ("{name} est à jour", "version {cur} (dernière : {latest}, publiée il y a {pub_dur})", ""),
        "en": ("{name} is up to date", "firmware {cur} (latest: {latest}, published {pub_dur} ago)", "")},
    "fw_rolling": {
        "fr": ("{name} : mise à jour {latest} en cours de déploiement", "installée {cur} ; {latest} publiée il y a {pub_dur} (Free déploie progressivement, un redémarrage peut ne pas encore l'obtenir)", "{advice}"),
        "en": ("{name}: update {latest} is rolling out", "installed {cur}; {latest} published {pub_dur} ago (Free deploys it gradually, so a restart may not get it yet)", "{advice}")},
    "fw_old": {
        "fr": ("{name} n'est pas à jour", "installée {cur}, dernière {latest} publiée il y a {pub_dur}", "{advice}"),
        "en": ("{name} is not up to date", "installed {cur}, latest {latest} published {pub_dur} ago", "{advice}")},
    "fw_unknown": {
        "fr": ("{name} : version inconnue", "", ""),
        "en": ("{name}: firmware version unknown", "", "")},
    "fw_noref": {
        "fr": ("{name} : version {cur}", "la dernière version n'a pas pu être lue sur dev.freebox.fr", ""),
        "en": ("{name}: firmware {cur}", "could not read the latest version from dev.freebox.fr", "")},
    "adv_server": {
        "fr": ("La box s'installe ses mises à jour seule, souvent la nuit. La redémarrer maintenant lui fait chercher la mise à jour au démarrage.", "", ""),
        "en": ("The box installs updates by itself, usually at night. Restarting it now makes it look for the update at startup.", "", "")},
    "adv_repeater": {
        "fr": ("Les répéteurs se mettent à jour seuls ; un redémarrage lui fait chercher la mise à jour.", "", ""),
        "en": ("Repeaters update by themselves; restarting it makes it look for the update at startup.", "", "")},
    "adv_player": {
        "fr": ("Le Player cherche ses mises à jour au démarrage ; le redémarrer installe la mise à jour.", "", ""),
        "en": ("The Player looks for updates when it starts; restarting it installs the update.", "", "")},

    # ------------------------------------------------------------------ Freebox Server
    "temp_ok": {
        "fr": ("Températures normales", "{list}", ""),
        "en": ("Temperatures are normal", "{list}", "")},
    "temp_hot": {
        "fr": ("La Freebox chauffe", "trop chaud : {hot}. {list}", "Laissez de l'espace autour de la box et évitez les meubles fermés."),
        "en": ("Freebox is running hot", "too hot: {hot}. {list}", "Leave space around the box and don't put it in a closed cabinet.")},
    "fan_stopped": {
        "fr": ("Un ventilateur est arrêté", "{list}", ""),
        "en": ("A fan is stopped", "{list}", "")},
    "uptime": {
        "fr": ("Freebox allumée depuis {up_dur}", "", ""),
        "en": ("Freebox up for {up_dur}", "", "")},
    "disk_issue": {
        "fr": ("Problème sur le disque interne", "état du disque : {state}", ""),
        "en": ("Internal disk issue", "disk status: {state}", "")},

    # ------------------------------------------------------------------ Wi-Fi
    "wifi_off": {
        "fr": ("Le Wi-Fi de la Freebox est éteint", "", ""),
        "en": ("Freebox Wi-Fi is turned off", "", "")},
    "radio_missing": {
        "fr": ("Une radio Wi-Fi n'est pas détectée", "{list}", "Redémarrez la Freebox ; si ça persiste, contactez Free."),
        "en": ("A Wi-Fi radio is not detected", "{list}", "Restart the Freebox; if it persists, contact Free.")},
    "radio_off": {
        "fr": ("Radio {band} « {name} » éteinte", "état : {state}", "{advice}"),
        "en": ("{band} radio “{name}” is off", "state: {state}", "{advice}")},
    "adv_radio_ps": {
        "fr": ("Normal avec l'économie d'énergie Wi-Fi : la Freebox éteint une radio inutile. La désactiver garde toutes les radios allumées.", "", ""),
        "en": ("Normal with Wi-Fi power saving: the Freebox switches off a radio it does not need. Turning power saving off keeps every radio on.", "", "")},
    "radio_ok": {
        "fr": ("Radio {band} « {name} » correcte", "canal {ch}, {width} MHz, occupé à {busy} %, {n} appareil(s)", ""),
        "en": ("{band} radio “{name}” is fine", "channel {ch}, {width} MHz wide, {busy}% busy, {n} device(s) connected", "")},
    "radio_busy": {
        "fr": ("Radio {band} « {name} » : canal encombré", "canal {ch}, {width} MHz, occupé à {busy} %, {n} appareil(s)", "Le canal le moins occupé en ce moment : {best} ({best_busy} %)."),
        "en": ("{band} radio “{name}”: congested channel", "channel {ch}, {width} MHz wide, {busy}% busy, {n} device(s) connected", "Least busy channel right now: {best} ({best_busy}%).")},
    "power_saving_on": {
        "fr": ("Économie d'énergie Wi-Fi activée", "la Freebox peut éteindre des radios quand elles ne servent pas", "À garder si tout fonctionne ; à désactiver si des appareils décrochent ou ne trouvent pas le 5 GHz."),
        "en": ("Wi-Fi power saving is on", "the Freebox may switch radios off when they are not needed", "Keep it if everything works; turn it off if devices drop at times or can't find the 5 GHz network.")},
    "power_saving_off": {
        "fr": ("Économie d'énergie Wi-Fi désactivée", "toutes les radios restent allumées, la box consomme un peu plus", ""),
        "en": ("Wi-Fi power saving is off", "every radio stays on, the box uses a little more power", "")},
    "planning_on": {
        "fr": ("Planification Wi-Fi active", "le Wi-Fi s'éteint à heures fixes (Freebox OS › Wi-Fi › Planification)", ""),
        "en": ("Wi-Fi planning is active", "Wi-Fi is switched off at scheduled times (Freebox OS › Wi-Fi › Planning)", "")},
    "weak_clients": {
        "fr": ("{n} appareil(s) avec un signal très faible", "{list}", "Ils perdent des paquets et décrochent. Rapprochez-les (ou le répéteur), puis lancez un test Wi-Fi sur l'un d'eux."),
        "en": ("{n} device(s) with a very weak signal", "{list}", "These lose packets and drop out. Move them or the repeater closer, then run a Wi-Fi test on one of them.")},
    "fair_clients": {
        "fr": ("{n} appareil(s) avec un signal moyen", "{list}", ""),
        "en": ("{n} device(s) with a fair signal", "{list}", "")},
    "clients_ok": {
        "fr": ("Tous les appareils Wi-Fi captent correctement", "{n} appareils, le plus faible à {weakest} dBm", ""),
        "en": ("Every Wi-Fi device has a usable signal", "{n} devices, weakest {weakest} dBm", "")},
    "legacy_clients": {
        "fr": ("{n} appareil(s) en Wi-Fi ancien (802.11b/g)", "{list}", "Courant pour les puces domotiques bon marché ; elles occupent plus l'antenne, gardez-les près d'un point d'accès."),
        "en": ("{n} device(s) on old Wi-Fi standards (802.11b/g)", "{list}", "Normal for cheap IoT chips; they use more airtime, so keep them close to an access point.")},

    # ------------------------------------------------------------------ répéteurs
    "no_repeater": {
        "fr": ("Aucun répéteur Freebox", "", ""),
        "en": ("No Freebox repeater", "", "")},
    "rep_down": {
        "fr": ("Répéteur « {name} » déconnecté", "état {status}, connexion {conn}", "Vérifiez qu'il est branché ; si son voyant est rouge, rapprochez-le de la Freebox."),
        "en": ("Repeater “{name}” is not connected", "status {status}, connection {conn}", "Check that it is plugged in; if its LED is red, move it closer to the Freebox.")},
    "rep_wired": {
        "fr": ("Répéteur « {name} » relié par câble", "liaison Ethernet", ""),
        "en": ("Repeater “{name}” is wired to the box", "ethernet backhaul", "")},
    "rep_far": {
        "fr": ("Répéteur « {name} » trop loin de la Freebox", "{link}", "Placez-le à mi-chemin entre la box et les appareils qu'il dessert."),
        "en": ("Repeater “{name}” is too far from the Freebox", "{link}", "Move it halfway between the box and the devices it serves.")},
    "rep_close": {
        "fr": ("Répéteur « {name} » trop près de la Freebox", "{link}", "Éloignez-le pour qu'il étende vraiment la couverture."),
        "en": ("Repeater “{name}” is too close to the Freebox", "{link}", "Move it further away so it actually extends coverage.")},
    "rep_ok": {
        "fr": ("Répéteur « {name} » : liaison {placement}", "{link}", ""),
        "en": ("Repeater “{name}”: link to the box is {placement}", "{link}", "")},
    "rep_link": {
        "fr": ("{type} {band} à {signal} dBm, placement « {placement} », ~{mbps} Mbit/s", "", ""),
        "en": ("{type} {band} at {signal} dBm, rated “{placement}”, ~{mbps} Mbit/s", "", "")},
    "rep_clients": {
        "fr": ("Répéteur « {name} » : {n} appareil(s) connecté(s)", "allumé depuis {up_dur}, IP {ip}", ""),
        "en": ("Repeater “{name}”: {n} device(s) connected", "up for {up_dur}, IP {ip}", "")},

    # ------------------------------------------------------------------ Players
    "player_on": {
        "fr": ("{name} est sur le réseau", "{ip}", ""),
        "en": ("{name} is on the network", "{ip}", "")},
    "player_absent": {
        "fr": ("{name} n'est pas vu sur le réseau", "{ip}", "Il est peut-être en veille profonde ou débranché."),
        "en": ("{name} is not seen on the network", "{ip}", "It may be in deep standby or unplugged.")},
    "player_no_perm": {
        "fr": ("Version des Players non vérifiée", "home-guardian n'a pas le droit de lire les informations du Player", "Freebox OS › Paramètres › Gestion des accès › Applications › home-guardian : cochez « Contrôle du Freebox Player »."),
        "en": ("Player firmware not checked", "home-guardian has no permission to read the Player's information", "Freebox OS › Settings › Access management › Applications › home-guardian: tick “Freebox Player control”.")},
    "player_unreachable": {
        "fr": ("{name} injoignable", "la box ne peut pas lui parler (veille ou éteint)", ""),
        "en": ("{name} is not reachable", "the box cannot talk to it right now (standby or off)", "")},

    # ------------------------------------------------------------------ sécurité
    "wifi_weak_enc": {
        "fr": ("Wi-Fi « {ssid} » mal protégé", "chiffrement : {enc}", "Passez en WPA2 (CCMP) ou WPA3 dans Freebox OS › Paramètres › Wi-Fi."),
        "en": ("Wi-Fi “{ssid}” is poorly protected", "encryption: {enc}", "Set WPA2 (CCMP) or WPA3 in Freebox OS › Settings › Wi-Fi.")},
    "wifi_enc_ok": {
        "fr": ("Réseaux Wi-Fi chiffrés", "{list}", ""),
        "en": ("Wi-Fi networks are encrypted", "{list}", "")},
    "wps_on": {
        "fr": ("WPS activé sur « {ssid} »", "", "Le WPS facilite l'appairage mais affaiblit la protection : désactivez-le s'il ne sert pas."),
        "en": ("WPS is on for “{ssid}”", "", "WPS eases pairing but weakens protection: turn it off if unused.")},
    "wifi_key_short": {
        "fr": ("Clé Wi-Fi courte sur « {ssid} »", "{len} caractères ; 16 ou plus recommandés", ""),
        "en": ("Short Wi-Fi key on “{ssid}”", "{len} characters; 16 or more recommended", "")},
    "ipv6_fw_off": {
        "fr": ("Pare-feu IPv6 désactivé", "les appareils ayant une adresse IPv6 publique sont joignables depuis Internet", "Activez-le : les connexions IPv6 entrantes sont alors bloquées, comme en IPv4."),
        "en": ("IPv6 firewall is off", "devices that get a public IPv6 address can be contacted directly from the internet", "Turn it on: incoming IPv6 connections are then blocked, like with IPv4.")},
    "ipv6_fw_on": {
        "fr": ("Pare-feu IPv6 activé", "les connexions IPv6 non sollicitées depuis Internet sont bloquées", ""),
        "en": ("IPv6 firewall is on", "unsolicited IPv6 connections from the internet are blocked", "")},
    "remote_access": {
        "fr": ("Freebox OS accessible depuis Internet", "accès distant sur le port {port}", "Sans problème avec un mot de passe fort si vous l'utilisez ; sinon désactivez-le."),
        "en": ("Freebox OS is reachable from the internet", "remote access on port {port}", "Fine if you use it with a strong password; otherwise turn it off.")},
    "remote_access_weak": {
        "fr": ("Freebox OS accessible depuis Internet avec un mot de passe faible", "accès distant sur le port {port}", "Changez tout de suite le mot de passe de Freebox OS, ou coupez l'accès distant."),
        "en": ("Freebox OS is reachable from the internet with a weak password", "remote access on port {port}", "Change the Freebox OS password now, or turn remote access off.")},
    "api_remote": {
        "fr": ("API Freebox accessible depuis Internet", "", "Désactivez-la si aucune application extérieure ne s'en sert."),
        "en": ("Freebox API is reachable from the internet", "", "Turn it off if no outside application uses it.")},
    "ping_wan": {
        "fr": ("La box répond au ping depuis Internet", "", ""),
        "en": ("The box answers ping from the internet", "", "")},
    "wol_wan": {
        "fr": ("Réveil à distance (Wake-on-LAN) depuis Internet activé", "", ""),
        "en": ("Wake-on-LAN from the internet is on", "", "")},
    "token_request": {
        "fr": ("Nouvelles demandes d'accès à l'API autorisées", "", "home-guardian étant associé, décochez « Permettre les nouvelles demandes d'associations » dans Freebox OS."),
        "en": ("New API access requests are allowed", "", "Now that home-guardian is paired, untick “Allow new pairing requests” in Freebox OS.")},
    "dmz": {
        "fr": ("DMZ activée", "tout le trafic entrant non sollicité part vers {ip}, exposé directement à Internet", "Désactivez la DMZ et ouvrez seulement les ports nécessaires."),
        "en": ("DMZ is on", "all unsolicited incoming traffic goes to {ip}, directly exposed to the internet", "Turn the DMZ off and forward only the ports you need.")},
    "redir_sensitive": {
        "fr": ("Port sensible exposé : {label}", "service(s) : {services} ; source autorisée : {src}. {comment}", "Ne publiez pas ces services sur Internet ; passez par un VPN."),
        "en": ("Sensitive port exposed: {label}", "service(s): {services}; allowed source: {src}. {comment}", "Don't publish these services on the internet; use a VPN instead.")},
    "redir": {
        "fr": ("Redirection active : {label}", "source autorisée : {src}. {comment}", "Vérifiez qu'elle sert toujours."),
        "en": ("Active port forward: {label}", "allowed source: {src}. {comment}", "Check that it is still needed.")},
    "redir_wide": {
        "fr": ("Plage de ports très large : {label}", "", ""),
        "en": ("Very wide port range: {label}", "", "")},
    "upnp_on": {
        "fr": ("UPnP activé", "les appareils du réseau peuvent ouvrir des ports vers Internet sans vous demander", "Utile à certaines consoles et visioconférences ; désactivez-le sinon."),
        "en": ("UPnP is on", "devices on the network can open ports to the internet by themselves", "Needed by some game consoles and video calls; turn it off if you don't need it.")},
    "upnp_off": {
        "fr": ("UPnP désactivé", "les appareils ne peuvent pas ouvrir de ports vers Internet d'eux-mêmes", ""),
        "en": ("UPnP is off", "devices can't open ports to the internet by themselves", "")},
    "upnp_redir": {
        "fr": ("Port ouvert par UPnP : {proto} {port} → {ip}:{iport}", "description fournie par l'appareil : « {desc} »", ""),
        "en": ("Port opened by UPnP: {proto} {port} → {ip}:{iport}", "description given by the device: “{desc}”", "")},
    "ftp_remote": {
        "fr": ("Serveur FTP accessible depuis Internet", "le FTP transmet les mots de passe en clair", ""),
        "en": ("FTP server reachable from the internet", "FTP sends passwords in clear text", "")},
    "ftp_anon": {
        "fr": ("FTP anonyme autorisé{write}", "", ""),
        "en": ("Anonymous FTP allowed{write}", "", "")},
    "ftp_local": {
        "fr": ("Serveur FTP activé (réseau local)", "", ""),
        "en": ("FTP server on (local network)", "", "")},
    "vpn_server": {
        "fr": ("Serveur VPN actif : {name}", "", ""),
        "en": ("VPN server running: {name}", "", "")},
    "vpn_conn": {
        "fr": ("Connexion VPN en cours : {user} depuis {src}", "serveur {vpn}, IP attribuée {ip}", "Vérifiez que c'est bien vous."),
        "en": ("Active VPN connection: {user} from {src}", "server {vpn}, assigned IP {ip}", "Make sure it is you.")},
    "new_redir": {
        "fr": ("NOUVELLE redirection de port : {key}", "absente du bilan précédent", ""),
        "en": ("NEW port forward: {key}", "not present in the previous checkup", "")},
    "new_upnp": {
        "fr": ("NOUVELLE ouverture UPnP : {key}", "description : « {desc} »", ""),
        "en": ("NEW UPnP opening: {key}", "description: “{desc}”", "")},
    "new_vpn_user": {
        "fr": ("NOUVEL utilisateur VPN : {login}", "", "Si vous ne l'avez pas créé, quelqu'un a accès à votre réseau."),
        "en": ("NEW VPN user: {login}", "", "If you didn't create it, someone has access to your network.")},
    "setting_changed": {
        "fr": ("Réglage modifié : {key}", "{old} → {new} depuis le bilan précédent", ""),
        "en": ("Setting changed: {key}", "{old} → {new} since the previous checkup", "")},
    "wifi_changed": {
        "fr": ("Wi-Fi « {ssid} » : {field} modifié", "{change}", ""),
        "en": ("Wi-Fi “{ssid}”: {field} changed", "{change}", "")},
    "night_upload": {
        "fr": ("Envoi important la nuit : {name}", "{mb} Mo envoyés entre 1 h et 6 h sur 24 h (seuil {limit} Mo)", "Normal pour une sauvegarde ou une synchronisation ; sinon, signe possible d'appareil compromis."),
        "en": ("Large upload at night: {name}", "{mb} MB sent between 1 am and 6 am over 24 h (threshold {limit} MB)", "Normal for a backup or a cloud sync; otherwise, a possible sign of a compromised device.")},

    # ------------------------------------------------------------------ appareils
    "dev_blocked_online": {
        "fr": ("Appareil bloqué toujours connecté : {name}", "{ip} — {link}", "Le refus Wi-Fi ne s'applique pas à un appareil câblé ; s'il est en Wi-Fi, changez la clé Wi-Fi."),
        "en": ("Blocked device still connected: {name}", "{ip} — {link}", "The Wi-Fi refusal doesn't apply to a wired device; if it is on Wi-Fi, change the Wi-Fi key.")},
    "dev_unknown": {
        "fr": ("{n} appareil(s) inconnu(s) connecté(s)", "{list}", "Ouvrez la page Appareils : marquez ceux que vous reconnaissez, bloquez les autres."),
        "en": ("{n} unknown device(s) connected", "{list}", "Open the Devices page: mark the ones you recognise as known, block the others.")},
    "dev_all_known": {
        "fr": ("Tous les appareils connectés sont connus", "{n} appareils", ""),
        "en": ("Every connected device is known", "{n} devices", "")},

    # ------------------------------------------------------------------ home-guardian lui-même
    "perms": {
        "fr": ("Droits de home-guardian sur la Freebox", "accordés : {granted}{missing}", "{advice}"),
        "en": ("home-guardian's rights on the Freebox", "granted: {granted}{missing}", "{advice}")},
    "perms_missing": {
        "fr": ("; manquants : {list}", "", "Freebox OS › Paramètres › Gestion des accès › Applications › home-guardian."),
        "en": ("; missing: {list}", "", "Freebox OS › Settings › Access management › Applications › home-guardian.")},
    "tuya_no_lease": {
        "fr": ("{n} objet(s) Tuya sans adresse IP fixe", "{list}", "Leur adresse peut changer : ajoutez un bail statique dans Freebox OS › DHCP."),
        "en": ("{n} Tuya device(s) without a fixed IP", "{list}", "Their IP may change: add a static lease in Freebox OS › DHCP.")},
    "tuya_lease_ok": {
        "fr": ("Tous les objets Tuya ont une adresse IP fixe", "{n} baux statiques", ""),
        "en": ("Every Tuya device has a fixed IP", "{n} static DHCP leases", "")},
    "tuya_unreachable": {
        "fr": ("{bad} objet(s) Tuya sur {n} ne répondent pas en local", "{list}", "Vérifiez qu'ils sont alimentés ; pour les plus faibles, lancez un test Wi-Fi."),
        "en": ("{bad} of {n} Tuya device(s) don't answer locally", "{list}", "Check that they are powered; for weak ones, run a Wi-Fi test.")},
    "tuya_ok": {
        "fr": ("Les {n} objets Tuya répondent en local", "le pilotage fonctionne sans le cloud", ""),
        "en": ("All {n} Tuya devices answer locally", "local control works without the cloud", "")},
    "tuya_cloud_ok": {
        "fr": ("Objets Tuya coupés d'Internet", "{covered}/{total} dans le profil Freebox « Tuya local »", ""),
        "en": ("Tuya devices are cut off from the internet", "{covered}/{total} in the Freebox profile “Tuya local”", "")},
    "tuya_cloud_partial": {
        "fr": ("Certains objets Tuya joignent encore le cloud", "{covered}/{total} dans le profil de blocage", "Page Maison › Cloud Tuya : rétablissez puis coupez à nouveau pour inclure les nouveaux."),
        "en": ("Some Tuya devices still reach the cloud", "{covered}/{total} in the blocking profile", "Smart home page › Tuya cloud: restore then cut it again to include the new ones.")},
    "tuya_cloud_open": {
        "fr": ("Les objets Tuya joignent le cloud", "le blocage Internet est désactivé ({total} objets)", "Réactivez-le pour qu'ils restent en local."),
        "en": ("Tuya devices can reach the cloud", "the internet block is off ({total} devices)", "Turn the block back on so they stay local-only.")},
    "ha_ok": {
        "fr": ("Home Assistant répond", "{msg}", ""),
        "en": ("Home Assistant is reachable", "{msg}", "")},
    "ha_err": {
        "fr": ("Home Assistant ne répond pas", "{msg}", "Vérifiez l'adresse et le jeton dans Réglages › Maison."),
        "en": ("Home Assistant does not answer", "{msg}", "Check the address and token in Settings › Smart home.")},
    "check_error": {
        "fr": ("Vérification impossible : {what}", "{msg}", ""),
        "en": ("Could not check: {what}", "{msg}", "")},
}

SECTIONS = {
    "internet": {"fr": "Internet", "en": "Internet"},
    "freebox": {"fr": "Freebox Server", "en": "Freebox Server"},
    "wifi": {"fr": "Wi-Fi", "en": "Wi-Fi"},
    "repeaters": {"fr": "Répéteurs", "en": "Repeaters"},
    "players": {"fr": "Players", "en": "Players"},
    "security": {"fr": "Sécurité", "en": "Security"},
    "devices": {"fr": "Appareils", "en": "Devices"},
    "guardian": {"fr": "home-guardian", "en": "home-guardian"},
}

FIX_TEXT = {
    "wifi_power_saving_off": {"fr": ("Désactiver l'économie d'énergie Wi-Fi", "Les appareils Wi-Fi peuvent se reconnecter (quelques secondes). La box consommera un peu plus."),
                              "en": ("Turn off Wi-Fi power saving", "Wi-Fi devices may reconnect (a few seconds). The box will use a little more power.")},
    "wifi_power_saving_on": {"fr": ("Activer l'économie d'énergie Wi-Fi", "Les appareils Wi-Fi peuvent se reconnecter (quelques secondes). La box pourra éteindre les radios inutiles."),
                             "en": ("Turn on Wi-Fi power saving", "Wi-Fi devices may reconnect (a few seconds). The box may switch unused radios off.")},
    "wifi_planning_off": {"fr": ("Désactiver la planification Wi-Fi", "Le Wi-Fi restera allumé en permanence."),
                          "en": ("Turn off Wi-Fi planning", "Wi-Fi will stay on at all times.")},
    "ipv6_firewall_on": {"fr": ("Activer le pare-feu IPv6", "Un service que vous hébergez vous-même en IPv6 (rare) ne serait plus joignable de l'extérieur."),
                         "en": ("Turn on the IPv6 firewall", "A service you host yourself over IPv6 (rare) would no longer be reachable from outside.")},
    "remote_access_off": {"fr": ("Couper l'accès distant", "Freebox OS ne s'ouvrira plus hors de la maison ; à la maison, rien ne change."),
                          "en": ("Turn off remote access", "Freebox OS will no longer open from outside the home; at home it keeps working.")},
    "api_remote_off": {"fr": ("Couper l'accès distant à l'API", "Les applications Freebox utilisées hors de la maison (sauf via VPN) ne fonctionneront plus."),
                       "en": ("Turn off remote API access", "Freebox apps used away from home (except through a VPN) will stop working.")},
    "token_request_off": {"fr": ("Refuser les nouvelles demandes d'association", "Pour associer une nouvelle application plus tard, il faudra rouvrir ce réglage."),
                          "en": ("Refuse new pairing requests", "To pair a new application later, you will have to turn this back on.")},
    "upnp_off": {"fr": ("Désactiver l'UPnP", "Les consoles ou applications de visio qui comptent sur l'UPnP peuvent avoir un NAT plus strict."),
                 "en": ("Turn off UPnP", "Game consoles or video-call apps that rely on UPnP may get a stricter NAT type.")},
    "wps_off": {"fr": ("Désactiver le WPS", "L'appairage par bouton ne fonctionnera plus ; la clé Wi-Fi reste valable."),
                "en": ("Turn off WPS", "Push-button pairing will stop working; the Wi-Fi key still works.")},
    "tuya_block_on": {"fr": ("Couper le cloud Tuya", "Les fonctions cloud de Smart Life (pilotage à distance, minuteries cloud) s'arrêtent ; le pilotage local continue."),
                      "en": ("Cut off the Tuya cloud", "Smart Life cloud features (remote control, cloud timers) stop; local control keeps working.")},
    "wifi_channel": {"fr": ("Passer sur le canal {ch}", "Les appareils de cette radio se déconnectent quelques secondes et se reconnectent sur le nouveau canal."),
                     "en": ("Switch to channel {ch}", "Devices on this radio will disconnect for a few seconds and reconnect on the new channel.")},
    "reboot_server": {"fr": ("Redémarrer la Freebox", "Internet, Wi-Fi, TV et téléphone coupés 3 à 5 minutes (plus si la mise à jour s'installe). home-guardian sera injoignable pendant ce temps."),
                      "en": ("Restart the Freebox", "Internet, Wi-Fi, TV and phone will be cut for about 3 to 5 minutes (longer if it installs the update). home-guardian will be unreachable meanwhile.")},
    "reboot_repeater": {"fr": ("Redémarrer le répéteur", "Les appareils connectés par ce répéteur perdent le Wi-Fi environ 2 minutes."),
                        "en": ("Restart the repeater", "Devices connected through this repeater will lose Wi-Fi for about 2 minutes.")},
    "reboot_player": {"fr": ("Redémarrer le Player", "La TV de ce Player s'arrête quelques minutes."),
                      "en": ("Restart the Player", "TV on this Player will stop for a few minutes.")},
}

BAND = {"2d4g": "2,4 GHz", "5g": "5 GHz", "6g": "6 GHz"}
BAND_EN = {"2d4g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz"}


def dur(seconds, lang):
    s = max(0, int(seconds or 0))
    if s < 3600:
        n, u = max(1, s // 60), ("min", "min")
    elif s < 86400:
        n, u = s // 3600, ("h", "h")
    else:
        n, u = s // 86400, ("jour(s)", "day(s)")
    return f"{n} {u[0] if lang == 'fr' else u[1]}"


def _fmt(tpl, v, lang):
    vals = {}
    for k, x in v.items():
        if k.endswith("_dur"):
            vals[k] = dur(x, lang)
        elif k.endswith("_list") or isinstance(x, list):
            vals[k] = ", ".join(str(i) for i in x)
        elif k == "band" and isinstance(x, str):
            vals[k] = (BAND if lang == "fr" else BAND_EN).get(x, x)
        elif isinstance(x, float) and lang == "fr":
            vals[k] = f"{x:g}".replace(".", ",")
        elif isinstance(x, dict) and "code" in x:         # texte imbriqué (conseil, lien, droits…)
            vals[k] = text(x["code"], x.get("v", {}), lang, part=x.get("part", 0))
        else:
            vals[k] = "" if x is None else x
    try:
        return tpl.format(**vals)
    except (KeyError, IndexError, ValueError):
        return tpl


def text(code, v, lang, part=0):
    entry = T.get(code)
    if not entry:
        return code
    return _fmt(entry.get(lang, entry["fr"])[part], v or {}, lang)


def render(f, lang):
    """Constat enregistré → constat lisible dans la langue demandée."""
    lang = "en" if lang == "en" else "fr"
    entry = T.get(f["code"], {})
    tr = entry.get(lang) or entry.get("fr") or (f["code"], "", "")
    v = f.get("v") or {}
    out = {"section": f["section"], "severity": f["sev"], "code": f["code"],
           "title": _fmt(tr[0], v, lang), "detail": _fmt(tr[1], v, lang), "advice": _fmt(tr[2], v, lang)}
    if f.get("device"):
        out["device"] = f["device"]
    if f.get("fix"):
        out["fix"] = fix_view(f["fix"], lang)
    return out


def fix_view(fix_id, lang):
    lang = "en" if lang == "en" else "fr"
    key, extra = fix_id, {}
    if fix_id.startswith("wifi_channel:"):
        key, extra = "wifi_channel", {"ch": fix_id.split(":")[2]}
    elif fix_id.startswith("wps_off:"):
        key = "wps_off"
    elif fix_id.startswith("reboot:"):
        key = "reboot_" + fix_id.split(":")[1]
    label, impact = FIX_TEXT.get(key, {}).get(lang, (fix_id, ""))
    return {"id": fix_id, "label": label.format(**extra), "impact": impact, "reboot": fix_id.startswith("reboot:")}
