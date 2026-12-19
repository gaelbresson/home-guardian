# home-guardian

**Votre Freebox voit tout ce qui se connecte chez vous. home-guardian en fait un gardien.**

![Accueil de home-guardian : bilan réseau noté 88/100, appareils connectés, présence de la famille, scènes et objets pilotables](docs/captures/accueil.png)

Domotique et sécurité réseau auto-hébergées pour les abonnés Freebox : repérez l'appareil inconnu
qui vient de se connecter, pilotez vos objets Tuya sans leur cloud, et laissez la maison réagir
seule, dans les limites que vous fixez.

> Un appareil inconnu se connecte à 3 h du matin ? Un message Telegram arrive, avec un bouton
> « Bloquer ». Personne à la maison depuis 24 h ? Les lumières simulent votre présence. Vous
> demandez « tout va bien à la maison ? » : l'assistant Claude répond, chiffres à l'appui.

- **Voir** : chaque appareil du réseau identifié (type, fabricant, services ouverts), bilan réseau
  et sécurité noté sur 100, corrections en un clic, journal des coupures Internet.
- **Piloter** : objets Tuya en local, Home Assistant, capteurs ESPHome, scènes, Alexa, voiture
  électrique Dacia / Renault.
- **Décider** : règles à quatre niveaux d'autonomie (noter, prévenir, demander, agir seule),
  simulées sur 7 jours avant activation, annulables pendant 30 min.
- **Protéger** : double authentification, secrets chiffrés, aucun port exposé, sauvegarde chiffrée
  chaque nuit.
- **Dialoguer** : Telegram, assistant Claude avec votre abonnement, serveur MCP.

*Self-hosted network guardian and local smart-home hub for Freebox (Free, France): device
discovery, network security audit, local Tuya control, rules engine, Telegram, Alexa, Claude and
MCP. Interface in French and English.*

Tout tourne en local dans Docker ; la Freebox est la source de vérité. Les objets Tuya sont
pilotés en local, sans leur cloud. Ne sortent du réseau que les services que vous activez :
Telegram, l'assistant Claude, Alexa (Amazon), la voiture (compte My Dacia / My Renault), la
récupération des clés Tuya par QR code, et la vérification des mises à jour sur dev.freebox.fr.

> Les captures de ce document viennent d'une instance de démonstration : personnes, appareils,
> adresses et mesures sont fictifs.

## Fonctionnalités

- [Appareils du réseau](#appareils-du-réseau)
- [Réseau et sécurité](#réseau-et-sécurité)
- [Maison : objets, scènes, consommation, vacances](#maison--objets-scènes-consommation-vacances)
- [Capteurs ESPHome](#capteurs-esphome)
- [Voiture électrique](#voiture-électrique-dacia--renault)
- [Autonomie : règles et décisions](#autonomie--règles-et-décisions)
- [Présence et habitudes](#présence-et-habitudes)
- [Notifications Telegram](#notifications-telegram)
- [Assistant Claude et serveur MCP](#assistant-claude-et-serveur-mcp)
- [Alexa](#alexa-skill-privée)
- [Fiabilité](#fiabilité)
- [Comptes et sécurité d'accès](#comptes-et-sécurité-daccès)
- [Interface](#interface)

### Appareils du réseau

![Liste des appareils : connectés, inconnus, bloqués, avec type deviné et adresse](docs/captures/appareils.png)

- **Fiche unique par appareil** (adresse MAC) : nom, pièce, icône, note, masquage ; identité
  (type deviné avec sa confiance, fabricant, modèle, système, versions, usages), réseau (adresses,
  Wi-Fi : point d'accès, signal, norme, débit), noms annoncés, services ouverts, points de
  vigilance, chronologie de ses événements, habitudes de connexion.
- **Découverte en temps réel** : la Freebox signale chaque arrivée et départ par WebSocket. Un
  appareil jamais vu déclenche l'événement « Nouvel appareil » ; un appareil bloqué qui revient
  déclenche une alerte critique. Le premier inventaire est silencieux.
- **Identification** passive (Freebox) et **active** (ports courants, bannières, certificat TLS,
  UPnP, mDNS, NetBIOS ; lecture seule) : dès l'arrivée d'un appareil, puis une fois par 24 h
  (désactivable dans Réglages › Système). Un changement d'identité (port qui s'ouvre, système ou
  modèle qui change) devient un événement. Les modules Tuya / Beken (nom d'hôte `lwip…`) et les
  fabricants d'objets (Tuya, Shelly, Sonoff…) sont reconnus comme objets connectés.
- **Confiance** : connu / inconnu / bloqué, approbation groupée des appareils connectés.
- **Bloquer** = refus en Wi-Fi (filtrage MAC) **et** coupure d'Internet (profil Freebox
  « home-guardian isolement », accès refusé en permanence). **Couper Internet** seul est aussi
  possible, y compris pour un appareil câblé. Ces actions demandent la ré-authentification et le
  droit « Modification des réglages » dans Freebox OS.
- **Membres de la famille** : liste et fiches en lecture, sans les risques ni les services, et
  sans les appareils masqués.

### Réseau et sécurité

![Page Réseau : bilan noté 88/100, points à surveiller avec correction en un clic, journal des coupures Internet](docs/captures/reseau.png)

- **Bilan réseau noté sur 100** (~1 min) : ligne fibre (signal optique, coupures), latence, DNS,
  HTTPS, IPv6, débit mesuré sur le serveur de test de Free ; Freebox Server (températures,
  ventilateurs, disque) ; Wi-Fi (radios, encombrement des canaux, signaux faibles, Wi-Fi ancien,
  économie d'énergie, planification) ; répéteurs ; Players ; **sécurité** (chiffrement, WPS, clé
  courte, pare-feu IPv6, accès distant, API distante, demandes d'association, DMZ, redirections et
  ports sensibles, UPnP, FTP, VPN) ; appareils inconnus ou bloqués encore connectés ; objets Tuya
  (IP fixe, réponse locale, cloud coupé), Home Assistant, droits de l'application. Chaque rubrique
  retire au plus 25 points ; un point critique plafonne la note à 79.
- **Bilan automatique quotidien** à l'heure choisie (4 h par défaut). Les membres voient le bilan
  sans la sécurité ni les corrections.
- **Changements depuis le bilan précédent** : nouvelle redirection, nouvelle ouverture UPnP,
  nouvel utilisateur VPN, réglage d'exposition modifié, Wi-Fi modifié (la clé n'est jamais
  conservée, seulement une empreinte). Un nouveau point critique ou une baisse de 10 points
  apparaît en alerte dans le fil.
- **Corrections en un clic** (administrateur, ré-authentification, droit « Modification des
  réglages ») : seules celles proposées par le dernier bilan sont acceptées, et leurs appels
  Freebox sont fixés côté serveur. Les **redémarrages** (Freebox, répéteur, Player) pour installer
  une mise à jour affichent leur impact avant confirmation.
- **Mises à jour** : versions installées comparées à celles publiées sur dev.freebox.fr.
- **Test Wi-Fi d'un appareil** (~25 s, page Réseau ou fiche appareil) : signal et débits relevés
  par la Freebox, reconnexions, changement de point d'accès, latence et pertes, comparaison avec
  le point d'accès, encombrement du canal. Les membres peuvent le lancer.
- **Trafic** : débit Internet et ports Ethernet (historique de la Freebox, 24 h / 72 h / 7 j),
  trafic par appareil Wi-Fi relevé toutes les 5 minutes (gardé 7 jours), plus gros
  consommateurs, **envois nocturnes** au-delà d'un seuil réglable.
- **Journal des coupures Internet** : relevé toutes les 30 s (état de la ligne vu par la Freebox
  + deux sondes TCP vers Internet), coupure comptée à partir de 2 relevés, type « ligne coupée /
  Internet injoignable / réseau local », débit mesuré toutes les 2 h, chutes confirmées (< 40 %
  de la médiane sur 7 jours), export CSV daté, utile comme preuve auprès de Free.
- Mesures depuis le conteneur sans privilège : ping ICMP « datagramme » (autorisé par Docker),
  sinon temps d'ouverture d'une connexion TCP.

### Maison : objets, scènes, consommation, vacances

![Page Maison : scènes, mode vacances, consommation électrique par prise, capteurs](docs/captures/maison.png)

- **Objets Tuya pilotés en local** (tinytuya, sans le cloud), groupés par pièce : voies,
  luminosité et teinte des ampoules. Mise à jour optimiste, état suivi en continu.
- **Extinction automatique** par voie (1 min à 24 h) : home-guardian programme la minuterie de
  l'objet dès qu'il s'allume, même par un bouton mural. Une connexion permanente est ouverte
  vers chaque objet concerné (un objet Tuya n'accepte qu'une connexion locale à la fois).
- **Interrupteurs liés** (va-et-vient) : un changement d'état est recopié sur les interrupteurs
  liés ; les échos de nos propres commandes sont ignorés, donc pas de boucle.
- **Santé et réactivité** : chaque objet est vérifié régulièrement ; « ne répond plus » /
  « de nouveau joignable » apparaissent dans le fil. Les administrateurs voient le temps de
  réponse de chaque objet sur 24 h / 7 j / 30 j, avec les échecs et la tendance.
- **Coupure du cloud Tuya** : les objets sont mis dans un profil Freebox « Tuya local », accès
  Internet refusé ; le pilotage local continue. Ré-authentification.
- **Localisation** des objets sans multidiffusion (impossible depuis Docker) : correspondance
  importée, fin de l'identifiant Tuya = adresse MAC, ou essai des clés sur les appareils dont le
  port 6668 est ouvert.
- **Clés par QR code** (Réglages › Maison) : code utilisateur de Smart Life puis scan ; clés
  chiffrées. **Home Assistant** : adresse + jeton chiffré, entités pilotables sur la page Maison.
- **Scènes** : suite d'actions Tuya / Home Assistant / pauses. Les membres les lancent, les
  administrateurs les créent.
- **Consommation électrique** : prises qui mesurent la puissance (`cur_power`), intégrée chaque
  minute en Wh par heure, coût au prix du kWh saisi, alertes par prise « ne consomme plus » et
  « allumée sans personne ».
- **Mode vacances** : simulation de présence sur les lumières choisies, horaires appris des
  4 dernières semaines (par demi-heure, semaine / week-end) avec du hasard ; programme de soirée
  tiré au sort faute d'historique. Activation par bouton ou automatique après 24 h sans personne ;
  arrêt au premier retour. Rapport Telegram quotidien (20 h).
- **Accueil personnalisable par compte** : tuiles (résumés, objets, scènes, entités HA, voiture),
  trois tailles, ordre libre, retour à la disposition par défaut.

### Capteurs ESPHome

Visibles dans la capture précédente, sous les scènes.

- **Reconnaissance automatique** : tout appareil qui expose le port 6053 (API native ESPHome) ou
  annonce `_esphomelib` en mDNS est proposé dans **Maison › Capteurs › Objets détectés**, et la
  règle « Nouvel objet à capteurs détecté » prévient sur Telegram.
- **Connexion en un clic** : home-guardian essaie la connexion, puis enregistre l'objet. Un objet
  chiffré demande la clé de sa ligne `api: encryption: key:` (une fois, mot de passe redemandé) ;
  elle est stockée chiffrée. Aucune tentative pour contourner une protection.
- **Valeurs en direct** : l'objet décrit ses entités et pousse chaque changement (pas de
  sondage). Capteurs binaires → événements `sensor.on` / `sensor.off` (un « off » n'est annoncé
  qu'après 15 s, pour ne pas faire de bruit) ; nombres et textes gardés en mémoire, écrits en
  base toutes les 30 s. Réglages et diagnostics masqués d'office (une mesure masquée ne
  déclenche rien). Reconnexion seule ; `sensor.offline` si l'objet ne répond plus.
- **Dans les règles** : déclencheurs « un capteur s'active / se désactive » (sur un capteur précis
  ou n'importe lequel, éventuellement « pendant au moins N minutes »), conditions « capteur actif /
  inactif », « mesure au-dessus / en dessous ». Une mesure d'un objet injoignable est inconnue :
  la condition est alors fausse.
- Connecteurs prévus ensuite, sur le même modèle : Shelly, Tasmota, WLED, reprise de Tuya.

### Voiture électrique (Dacia / Renault)

![Carte Voiture : batterie, autonomie, charge en cours, kilométrage, commandes de climatisation et de charge](docs/captures/voiture.png)

Testé avec une Dacia Spring ; les autres électriques Renault / Dacia passent par la même API.
- **Connexion** (depuis la carte « Voiture » de la page Maison) : identifiants du compte de l'appli
  My Dacia / My Renault, mot de passe chiffré. home-guardian utilise `renault-api`, l'API
  **non officielle** de ces applis (celle de l'intégration Renault de Home Assistant).
- **Tableau de bord** (page Maison, tuile d'accueil) : batterie, autonomie, charge en cours,
  kilométrage, climatisation, position. Relevé toutes les 20 min ; le rafraîchissement manuel est
  limité, car Renault bloque les comptes trop sollicités.
- **Commandes** (membres compris, journalisées) : climatisation marche / arrêt avec consigne
  (16 à 26 °C), démarrer / interrompre une charge.
- **Historique des recharges** mois par mois (énergie, durée), un événement à chaque nouvelle
  recharge.
- **Relevé annuel pour la copropriété** (exercice décembre → novembre) : mois saisis à la main
  ou relevés Renault majorés d'un pourcentage de pertes de charge, prix du kWh mois par mois
  (Tarif Bleu EDF Base préremplis, révisions à ajouter), sommes versées par mois ou pour
  l'année, solde. Export CSV et **rapport PDF** d'une page (en-tête libre, récapitulatif,
  détail mensuel, méthode de calcul).
- **À adapter à votre situation** : le relevé a été écrit pour une copropriété précise.
  - `AUTO_FROM = "2026-12"` ([app/home/car.py](app/home/car.py)) : avant ce mois, les recharges
    sont saisies à la main (relevé fourni par la copropriété) ; à partir de ce mois, elles viennent
    des relevés Renault. Valeur fixée dans le code : à modifier, puis reconstruire l'image.
  - `YEAR_END = 11` (même fichier) : l'exercice se termine en novembre. Même remarque.
  - **Majoration pour pertes de charge : 8,7 % par défaut**, valeur propre à une installation
    particulière. L'énergie annoncée par Renault est celle entrée dans la batterie ; la prise en
    consomme un peu plus. Elle se règle dans la carte « Voiture » (0 à 50 %) : mettez-y l'écart
    constaté chez vous.

### Autonomie : règles et décisions

![Règles d'autonomie : chaque règle avec son déclencheur, sa condition, son action et son niveau](docs/captures/regles.png)

- **Règles** (page Autonomie) : *quand* (nouvel appareil, arrivée / départ d'un appareil, heure
  inhabituelle, pic d'envoi, envoi nocturne, objet hors ligne, alerte du bilan, arrivée / départ
  d'une personne, tout le monde parti, premier retour, heure fixe, capteur) — *si* (personne /
  quelqu'un à la maison, telle personne là ou absente, plage horaire, confiance de l'appareil,
  état ou mesure d'un capteur) — *alors* (prévenir, bloquer l'appareil, lui couper Internet,
  allumer / éteindre un objet, lancer une scène, Home Assistant, bilan réseau). Délai minimal
  entre deux déclenchements. Avant d'allumer ou d'éteindre un objet, son état est vérifié : un
  ordre déjà réalisé n'est ni renvoyé ni notifié (noté « déjà fait » dans le journal).
- **Niveau d'autonomie par règle** : *Noter* (journal seulement), *Prévenir* (message, rien
  n'est fait), *Demander* (boutons « Faire / Ignorer » dans Telegram ou l'appli ; sans réponse
  en 30 min, rien n'est fait), *Agir seule* (fait, puis bouton « Annuler » pendant 30 min).
  L'annulation débloque, rétablit Internet, ou remet les objets dans leur état d'avant.
- **Simulation** : avant d'enregistrer, « Simuler sur 7 jours » rejoue les événements enregistrés
  (avec la présence de l'époque) et montre quand la règle se serait déclenchée.
- **Règles de départ** : alertes simples actives (nouvel appareil, appareil bloqué qui revient,
  objet hors ligne, point critique du bilan, envois inhabituels, retour d'Internet, débit
  anormalement faible, problème de fonctionnement, sauvegarde ratée…) ; « Appareil inconnu
  pendant l'absence : le bloquer » et « Tout le monde est parti : bilan réseau » sont à activer
  soi-même.

![Journal des décisions : une décision en attente de confirmation avec les boutons Faire et Ignorer](docs/captures/journal.png)

- **Journal des décisions** : ce qui a été noté, proposé, fait, refusé, expiré ou annulé, et par
  qui. Badge du nombre de décisions en attente dans le menu.

### Présence et habitudes

![Présence : qui est à la maison, appareils rattachés, historique sur 7 jours](docs/captures/presence.png)

- **Présence** : chaque personne est rattachée à ses appareils (téléphone surtout). Arrivée
  immédiate, départ après un délai sans aucun de ses appareils (veille des téléphones), réglable
  de 3 à 60 min (15 par défaut). Historique jusqu'à 31 jours en frise semaine ou journée,
  navigable ; tuile d'accueil.
- **Habitudes apprises** : heures de connexion de chaque appareil (semaine / week-end, visibles
  sur sa fiche). Après 7 jours, une connexion à une heure inhabituelle est signalée ; un envoi
  d'une heure très au-dessus de l'habitude aussi ; chaque matin à 6 h, les gros envois nocturnes.

### Notifications Telegram

- Bot créé avec @BotFather, jeton chiffré, réception par interrogation (rien n'est exposé).
- Chaque compte se lie avec un code à usage unique (Réglages › Notifications) et choisit
  « Tout / L'important / Rien ».
- Seuls les administrateurs voient et utilisent les boutons « Faire / Ignorer / Annuler »,
  vérifiés à chaque appui ; les groupes sont ignorés.
- Commandes : /etat, /presence, /attente, /aide. Un message libre part à l'assistant Claude (voir
  ci-dessous), avec les droits du compte lié ; `/nouveau` repart de zéro.

### Assistant Claude et serveur MCP

![Assistant : réponse de Claude sur l'état de la maison et un nouvel appareil, avec les outils utilisés](docs/captures/assistant.png)

- **Assistant** (page Assistant, et Telegram pour toute la famille) : conversation avec Claude sur
  la maison. Claude Code tourne dans le conteneur avec **votre abonnement** (jeton de
  `claude setup-token`, chiffré), sans clé d'API. Il ne reçoit **aucun outil intégré** (ni
  commandes, ni fichiers, ni web) : seulement les outils de home-guardian, par un jeton interne
  éphémère qui a les droits du compte qui pose la question. Les conversations sont privées et
  reprennent leur contexte.
- **Budget : au plus 20 % de la fenêtre de 5 h** (réglable de 5 à 50 %). Claude Code transmet
  l'utilisation de la fenêtre ; l'assistant se voit attribuer la hausse qu'il provoque. Sans
  mesure, la part est estimée d'après le coût de la requête (rapport appris sur les mesures, ou
  capacité prudente réglable). Une question est refusée dès que la part atteint la limite, et
  chaque requête est bornée (`--max-budget-usd`) au reste disponible. Le décompte est prudent :
  un usage de Claude en même temps sur le PC est aussi compté. Modèle au choix (Haiku, Sonnet,
  Opus), nombre d'étapes limité.
- **Rapport hebdomadaire** (lundi 8 h par défaut, réglable) : chiffres de la semaine rassemblés par
  home-guardian, synthèse rédigée par Claude en une requête courte sans outils ; sans IA si le
  budget est atteint ou l'assistant non configuré. Envoi Telegram, historique, tuile d'accueil.
- **Serveur MCP** (`…/api/mcp`, HTTP, jeton d'API `hg_…`) : 26 outils (vue d'ensemble, appareils,
  événements, présence, objets, scènes, Home Assistant, capteurs, bilan, trafic, habitudes, test
  Wi-Fi, règles, décisions, budget, consommation, coupures, mode vacances). Les outils suivent le
  rôle du jeton. Bloquer ou couper Internet passe par `propose_action` : une décision à confirmer
  dans l'appli ou sur Telegram.

Mise en route : `docker exec -it -e HOME=/data/claude home-guardian claude setup-token`, ouvrir le
lien, se connecter à son compte Claude, puis coller le jeton dans Réglages › Assistant.

### Alexa (skill privée)

Alexa pilote les objets Tuya **en local**, par home-guardian : les objets restent coupés d'Internet.
- **Liaison de compte** (OAuth 2.0, « Auth Code Grant ») : l'application Alexa ouvre
  `…/api/alexa/oauth/authorize`, on se connecte à home-guardian (mot de passe + second facteur) et
  on accepte. Seules les adresses de retour d'Amazon sont admises ; codes à usage unique (5 min),
  jetons d'une heure avec rotation du jeton de rafraîchissement. Ces jetons ne servent qu'aux
  commandes Alexa : ils n'ouvrent ni l'API ni le serveur MCP.
- **Commandes** : une petite fonction AWS Lambda (`app/alexa/lambda_function.py`, téléchargeable
  dans Réglages › Alexa) relaie chaque commande vers `…/api/alexa/directive` avec un secret de
  relais. Pris en charge : découverte (chaque voie = un appareil, ampoules en « lumière »,
  scènes), allumer / éteindre, luminosité (régler la luminosité allume l'ampoule), état,
  scènes, AcceptGrant. Choix des objets exposés et des scènes.
- **Présence pour les routines Alexa** : « Maison occupée » et un capteur par personne, exposés en
  détecteurs de mouvement ; changements poussés à l'Event Gateway d'Amazon (Europe) après
  activation de « Send Alexa Events » et saisie de l'Alexa Client Id / Secret.
- Mise en place pas à pas (≈ 20 min) dans **Réglages › Alexa** : skill « Smart Home » en mode
  développement sur votre compte Amazon (sans publication), fonction Lambda en région
  eu-west-1, valeurs à recopier. Le frontal doit laisser passer `…/api/alexa/oauth/token` et
  `…/api/alexa/directive` depuis Internet.
- Limite : l'état des objets n'est pas poussé vers Alexa (pas de rapport proactif) ;
  l'application Alexa le relit quand on ouvre un appareil.

### Fiabilité

- **Sauvegarde automatique** (Réglages › Sauvegarde) : chaque nuit, copie cohérente de la base,
  compressée et chiffrée avec la clé maître (`.hgbak`), déposée sur le disque de la Freebox par
  l'API (WebSocket d'upload), avec rotation (14 par défaut). Prérequis : dans Freebox OS, cocher
  « Accès au gestionnaire de fichiers » pour l'application home-guardian.
- **Restauration** depuis la liste ou depuis un fichier : la sauvegarde est vérifiée (clé,
  intégrité, schéma, présence d'un administrateur), puis home-guardian s'arrête et Docker le
  relance sur la base restaurée ; l'ancienne reste dans `data/home-guardian.db.before-restore-…`.
  Sans le fichier `.env` d'origine, une sauvegarde est illisible. `data/claude` n'en fait pas partie.
- **Auto-surveillance** (Réglages › Système) : toutes les 5 min, Freebox, Internet, sauvegarde,
  objets Tuya muets depuis 24 h, Alexa (liaison, secret Lambda), Telegram, espace disque.
  Dégradation et retour à la normale publiés en `system.health`, et envoyés sur Telegram par les
  règles de départ.
- **Client Freebox unique** : une seule association « home-guardian », session partagée et
  renouvelée automatiquement, événements en temps réel par WebSocket, avec repli sur une
  interrogation périodique en cas de coupure.

### Comptes et sécurité d'accès

- **Comptes et rôles** : Administrateur (tout) et Membre de la famille. Premier compte créé avec
  le code de démarrage affiché dans les journaux du conteneur ; les suivants par invitation
  (code à usage unique, 24 h, rôle choisi).
- **Double authentification** (TOTP, toute application d'authentification) : obligatoire pour les
  administrateurs, facultative pour les membres ; 8 codes de secours à usage unique.
- **Ré-authentification** avant toute action sensible (inviter, changer un rôle, associer la box,
  bloquer un appareil, créer un jeton…) : code TOTP redemandé, valable 10 minutes.
- **Sessions** révocables, limitation des tentatives de connexion (par adresse et par compte),
  protection contre les requêtes d'autres sites, en-têtes de sécurité stricts.
- **Jetons d'API** (`Authorization: Bearer hg_…`) : ils agissent avec les droits de leur
  propriétaire, sans pouvoir gérer les comptes, les jetons ni les actions sensibles.
- **Secrets chiffrés** au repos (jeton Freebox, clés Tuya, jetons Telegram, Claude, Home
  Assistant, mot de passe de la voiture…) avec une clé maître fournie hors du volume de données.
- **Fil d'activité en direct** (Server-Sent Events) et **journal d'audit** de toute action.

### Interface

<img src="docs/captures/mobile.png" alt="Accueil sur téléphone, avec la barre de navigation en bas" width="260" align="right">

- **Bilingue** français / anglais, choisi par compte ; libellés de l'identification traduits.
- Thème clair / sombre / automatique, 7 couleurs d'accent, densité réglable.
- **Adaptée au mobile** : barre de navigation en bas, aucune page plus large que l'écran.
- **Appli installable** sur l'écran d'accueil (manifeste, icônes, service worker) : seule
  l'interface est gardée en cache, jamais les données `/api` ; page d'attente hors connexion.
  Actif seulement en HTTPS.
- Interface Preact + htm servie localement, sans étape de compilation.

<br clear="right">

## Installation

Prérequis : une Freebox, Docker Desktop sous Windows (les scripts
`start.bat` et `init-env.ps1` sont pour Windows) et un frontal HTTPS (reverse proxy : Caddy,
Traefik, nginx…) qui rejoint le réseau Docker `home-guardian_default`.

Depuis le dossier du projet :

```bat
start.bat
```

Au premier lancement, `start.bat` :

1. crée `.env` à partir de `.env.example` et y génère la **clé maître** (`HG_MASTER_KEY`), via le
   script `init-env.ps1` (les valeurs déjà renseignées dans `.env` sont conservées) ;
2. construit et démarre le conteneur (`docker compose up -d --build`) ;
3. affiche le **code de démarrage**.

> **Sauvegardez le fichier `.env` hors du PC** : sans la clé maître, les secrets enregistrés
> (jeton Freebox, clés Tuya…) sont illisibles. Sauvegardez aussi le dossier `data`.

Ensuite :

1. Dans votre frontal, créer la route **`/home-guardian` → `home-guardian:8000`** (préfixe retiré,
   le frontal envoie `X-Forwarded-Prefix`), puis l'appliquer.
2. Ouvrir <https://example.com/home-guardian/>, saisir le code de démarrage et créer
   le premier compte administrateur.
3. Activer la double authentification (QR code), conserver les codes de secours.
4. **Réglages › Freebox › Associer la Freebox**, puis valider sur l'écran de la Freebox Server.
   Si la box refuse, activer temporairement « Permettre les nouvelles demandes d'associations »
   dans Freebox OS › Paramètres › Gestion des accès.
5. Dans Freebox OS › Gestion des accès › Applications › home-guardian, cocher **Modification des
   réglages** (nécessaire aux corrections du bilan et au blocage des appareils).

Mot de passe administrateur perdu : un nouveau code de démarrage s'affiche à chaque redémarrage
(`docker logs home-guardian`) et permet de créer un administrateur de secours.

## Configuration (`.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `HG_MASTER_KEY` | — | Clé maître des secrets (obligatoire, générée par `start.bat`) |
| `HG_FREEBOX_URL` | `http://192.168.1.254` | Adresse locale de la Freebox |
| `HG_DEVICE_NAME` | `home-guardian` | Nom affiché sur la box lors de l'association |
| `HG_LAN_SUBNET`, `HG_HOST_IP` | | Réseau local et adresse du PC |
| `HG_DEFAULT_LANG` | `fr` | Langue par défaut |
| `HG_SESSION_IDLE_MINUTES` | `120` | Déconnexion après inactivité |
| `HG_SESSION_MAX_HOURS` | `336` | Durée maximale avec « rester connecté » |
| `HG_SUDO_MINUTES` | `10` | Validité d'une ré-authentification |
| `HG_COOKIE_SECURE` | `auto` | Cookies Secure selon le frontal |

## Sécurité du déploiement

- Aucun port publié : seul le frontal joint le conteneur.
- Conteneur en lecture seule (sauf `/data` et `/tmp`), utilisateur non root, aucune capacité
  Linux, pas d'élévation de privilèges.
- Base SQLite dans `data/` ; secrets chiffrés (Fernet) avec la clé maître de `.env`.

## Développement

```bash
pip install -r requirements-dev.txt
pytest -q          # Freebox, Tuya, Claude et Telegram simulés : aucun accès réseau
```

Lancement local sans Docker :

```bash
HG_DATA=./data HG_MASTER_KEY=<clé> uvicorn app.main:app --port 8800
```

## Structure

```
app/
  main.py          démarrage, sécurité HTTP, routes
  config.py        configuration (.env)
  db.py            SQLite (WAL) et migrations
  security.py      mots de passe, TOTP, chiffrement, jetons
  auth.py          sessions, jetons d'API, rôles, ré-authentification
  events.py        bus d'événements, flux temps réel, journal d'audit
  freebox/client.py  client Freebox : association, session, WebSocket, repli
  devices/         registre des appareils, identification, blocage / isolement, tâches de fond
  reliability/     sauvegarde chiffrée, journal des coupures, auto-surveillance
  alexa/           skill Alexa privée : liaison de compte (OAuth), commandes, relais Lambda
  assistant/       Claude Code (abonnement), budget 5 h, serveur MCP, rapport hebdomadaire
  auto/            présence, habitudes, moteur de règles, bot Telegram, textes serveur
  network/         bilan noté (checkup), textes FR/EN, corrections, test Wi-Fi, trafic, mesures
  sensors/         capteurs : modèle commun, connecteurs (ESPHome), reconnaissance automatique
  home/            Tuya local (pilotage, auto-off, liaisons, santé, cloud, réactivité), clés QR,
                   Home Assistant, scènes, consommation, mode vacances, voiture et relevé PDF
  routes/          API : authentification et profil, comptes, Freebox / événements / système,
                   appareils, maison (objets, scènes, tuiles, voiture), consommation / vacances
                   / présence Alexa, réseau, autonomie, assistant, Alexa, capteurs, fiabilité
  static/          interface (Preact + htm servis localement, sans compilation), i18n fr / en,
                   manifeste et service worker (appli installable)
docs/captures/     captures d'écran du README (instance de démonstration, données fictives)
tests/             tests automatiques (Freebox simulée avec WebSocket, objets Tuya simulés)
```

## Licence

[MIT](LICENSE). Aucune garantie : home-guardian peut bloquer des appareils et modifier les
réglages de la Freebox, et utilise des API non officielles (Renault, Tuya) qui peuvent changer
sans préavis.

Projet indépendant, sans lien avec Free, Renault / Dacia, Tuya, Amazon ou Anthropic. Les marques
citées appartiennent à leurs propriétaires.
