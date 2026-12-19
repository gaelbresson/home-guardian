"""Base SQLite (mode WAL) et migrations successives.

Une seule connexion partagée, protégée par un verrou : les requêtes sont courtes et
SQLite en WAL sert les lectures sans bloquer. Les traitements lourds tournent dans
des fils séparés et passent par les mêmes fonctions.
"""

import json
import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

MIGRATIONS = [
    # 1 — socle : comptes, sessions, secrets, réglages, journal, événements
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        pw_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin','member')),
        lang TEXT NOT NULL DEFAULT 'fr',
        prefs TEXT NOT NULL DEFAULT '{}',
        totp_secret TEXT,            -- chiffré
        totp_enabled INTEGER NOT NULL DEFAULT 0,
        totp_last_step INTEGER NOT NULL DEFAULT 0,
        recovery TEXT NOT NULL DEFAULT '[]',   -- empreintes des codes de secours
        pw_version INTEGER NOT NULL DEFAULT 1,
        created INTEGER NOT NULL,
        last_login INTEGER
    );
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,         -- empreinte SHA-256 du jeton de session
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created INTEGER NOT NULL,
        last_seen INTEGER NOT NULL,
        expires INTEGER NOT NULL,
        remember INTEGER NOT NULL DEFAULT 0,
        mfa_ok INTEGER NOT NULL DEFAULT 0,     -- second facteur validé pour cette session
        sudo_until INTEGER NOT NULL DEFAULT 0, -- ré-authentification récente
        pw_version INTEGER NOT NULL,
        ip TEXT, ua TEXT
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    CREATE TABLE invites (
        code_hash TEXT PRIMARY KEY,
        role TEXT NOT NULL,
        created_by INTEGER,
        created INTEGER NOT NULL,
        expires INTEGER NOT NULL,
        used_by INTEGER
    );
    CREATE TABLE api_tokens (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created INTEGER NOT NULL,
        last_used INTEGER
    );
    CREATE TABLE secrets (name TEXT PRIMARY KEY, value TEXT NOT NULL, updated INTEGER NOT NULL);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE audit (
        id INTEGER PRIMARY KEY,
        ts INTEGER NOT NULL,
        actor TEXT NOT NULL,         -- compte, « règle:… », « telegram:… », « assistant », « système »
        source TEXT NOT NULL,        -- ui, api, rule, telegram, assistant, system
        action TEXT NOT NULL,
        target TEXT,
        detail TEXT NOT NULL DEFAULT '{}',
        result TEXT NOT NULL DEFAULT 'ok',
        ip TEXT
    );
    CREATE INDEX audit_ts ON audit(ts);
    CREATE TABLE events (
        id INTEGER PRIMARY KEY,
        ts INTEGER NOT NULL,
        type TEXT NOT NULL,          -- ex. device.reachable, freebox.connected
        severity TEXT NOT NULL DEFAULT 'info',   -- info, notice, warning, critical
        device TEXT,                 -- adresse MAC si l'événement concerne un appareil
        data TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX events_ts ON events(ts);
    CREATE INDEX events_device ON events(device, ts);
    """,
    # 2 — appareils : fiche unique par adresse MAC, observations datées
    """
    CREATE TABLE devices (
        mac TEXT PRIMARY KEY,
        name TEXT,                   -- nom choisi par l'utilisateur
        auto_name TEXT,              -- nom annoncé (Freebox / station Wi-Fi)
        vendor TEXT,
        host_type TEXT,              -- type déclaré dans Freebox OS
        room TEXT,
        icon TEXT,
        hidden INTEGER NOT NULL DEFAULT 0,
        trust TEXT NOT NULL DEFAULT 'unknown' CHECK (trust IN ('unknown','known','blocked')),
        note TEXT,
        first_seen INTEGER NOT NULL,
        last_seen INTEGER,
        active INTEGER NOT NULL DEFAULT 0,
        ips TEXT NOT NULL DEFAULT '[]',
        interface TEXT,
        host TEXT NOT NULL DEFAULT '{}',      -- dernier objet LanHost de la Freebox
        station TEXT,                         -- dernière station Wi-Fi (JSON) ou NULL
        identity TEXT NOT NULL DEFAULT '{}',  -- synthèse : type, système, modèle, usages
        wifi_blocked INTEGER NOT NULL DEFAULT 0,
        isolated INTEGER NOT NULL DEFAULT 0,
        probed_at INTEGER,
        updated INTEGER NOT NULL
    );
    CREATE INDEX devices_room ON devices(room);
    CREATE TABLE device_observations (
        id INTEGER PRIMARY KEY,
        mac TEXT NOT NULL REFERENCES devices(mac) ON DELETE CASCADE,
        ts INTEGER NOT NULL,
        kind TEXT NOT NULL,          -- probe, identity
        data TEXT NOT NULL
    );
    CREATE INDEX observations_mac ON device_observations(mac, kind, ts);
    """,
    # 3 — maison : objets Tuya (clé chiffrée), interrupteurs liés, scènes
    """
    CREATE TABLE tuya_devices (
        id TEXT PRIMARY KEY,         -- identifiant Tuya (gwId)
        name TEXT,                   -- nom Smart Life
        key_enc TEXT,                -- clé locale chiffrée
        category TEXT, product_name TEXT, model TEXT,
        mapping TEXT NOT NULL DEFAULT '{}',   -- points de données (dp -> code, type, valeurs)
        mac TEXT, ip TEXT, version TEXT,
        online INTEGER NOT NULL DEFAULT 0,
        last_ok INTEGER, last_error TEXT,
        checks INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0,
        dps TEXT NOT NULL DEFAULT '{}',       -- dernier état connu
        dps_at INTEGER,
        auto_off TEXT NOT NULL DEFAULT '{}',  -- {dp interrupteur: secondes}
        updated INTEGER NOT NULL
    );
    CREATE INDEX tuya_mac ON tuya_devices(mac);
    CREATE TABLE tuya_links (
        id TEXT PRIMARY KEY,
        a_id TEXT NOT NULL, a_dp TEXT NOT NULL,
        b_id TEXT NOT NULL, b_dp TEXT NOT NULL,
        created INTEGER NOT NULL
    );
    CREATE TABLE scenes (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        icon TEXT,
        actions TEXT NOT NULL DEFAULT '[]',   -- [{kind: tuya|ha|delay, …}]
        created_by TEXT,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL
    )
    """,
    # 4 : réseau — bilans notés, tests Wi-Fi, relevés de trafic par appareil
    """
    CREATE TABLE checkups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        trigger TEXT NOT NULL,
        actor TEXT,
        score INTEGER NOT NULL,
        findings TEXT NOT NULL,
        kpis TEXT NOT NULL,
        snapshot TEXT
    );
    CREATE INDEX checkups_ts ON checkups(ts);
    CREATE TABLE wifi_tests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mac TEXT NOT NULL,
        ts INTEGER NOT NULL,
        score INTEGER NOT NULL,
        result TEXT NOT NULL
    );
    CREATE INDEX wifi_tests_mac ON wifi_tests(mac, ts);
    CREATE TABLE traffic (
        mac TEXT NOT NULL,
        ts INTEGER NOT NULL,
        dt INTEGER NOT NULL,
        up INTEGER NOT NULL,
        down INTEGER NOT NULL
    );
    CREATE INDEX traffic_mac_ts ON traffic(mac, ts);
    CREATE INDEX traffic_ts ON traffic(ts)
    """,
    # 5 : autonomie — personnes et présence, habitudes apprises, règles, décisions, Telegram
    """
    CREATE TABLE persons (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        macs TEXT NOT NULL DEFAULT '[]',
        home INTEGER,                -- NULL = pas encore déterminé
        since INTEGER,
        created INTEGER NOT NULL
    );
    CREATE TABLE presence_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person TEXT NOT NULL,
        ts INTEGER NOT NULL,
        home INTEGER NOT NULL
    );
    CREATE INDEX presence_log_ts ON presence_log(ts);
    CREATE TABLE habits (
        mac TEXT NOT NULL,
        slot INTEGER NOT NULL,       -- heure (0-23) + 24 le week-end
        seen INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (mac, slot)
    );
    CREATE TABLE rules (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        template TEXT,
        trigger TEXT NOT NULL,
        conditions TEXT NOT NULL DEFAULT '[]',
        actions TEXT NOT NULL DEFAULT '[]',
        autonomy TEXT NOT NULL DEFAULT 'notify',
        recipients TEXT NOT NULL DEFAULT 'admins',
        cooldown INTEGER NOT NULL DEFAULT 600,
        created_by TEXT,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        last_fired INTEGER,
        fired INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rule_id TEXT,
        rule_name TEXT,
        ts INTEGER NOT NULL,
        status TEXT NOT NULL,        -- observed, notified, pending, done, partial, failed, refused, expired, undone
        autonomy TEXT NOT NULL,
        context TEXT NOT NULL,       -- événement déclencheur
        actions TEXT NOT NULL,
        results TEXT,
        undo TEXT,
        expires INTEGER,
        decided_by TEXT,
        decided_at INTEGER
    );
    CREATE INDEX decisions_ts ON decisions(ts);
    CREATE INDEX decisions_status ON decisions(status);
    CREATE TABLE telegram_chats (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        chat_id INTEGER NOT NULL,
        tg_name TEXT,
        level TEXT NOT NULL DEFAULT 'all',
        linked INTEGER NOT NULL
    )
    """,
    # 6 : assistant — consommation (part de la fenêtre de 5 h), conversations, rapports hebdomadaires
    """
    CREATE TABLE ai_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        kind TEXT NOT NULL,          -- chat, report
        user_id INTEGER,
        model TEXT,
        window_reset INTEGER,        -- fin de la fenêtre de 5 h (si connue)
        util_before REAL,
        util_after REAL,
        share REAL NOT NULL,         -- points de pourcentage de la fenêtre attribués à l'assistant
        measured INTEGER NOT NULL,   -- 1 = mesuré par Claude Code, 0 = estimé d'après le coût
        cost_usd REAL,
        tokens_in INTEGER,
        tokens_out INTEGER,
        duration_ms INTEGER,
        status TEXT NOT NULL
    );
    CREATE INDEX ai_usage_ts ON ai_usage(ts);
    CREATE TABLE ai_chats (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT,
        session_id TEXT,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL
    );
    CREATE TABLE ai_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL REFERENCES ai_chats(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        text TEXT NOT NULL,
        tools TEXT,
        share REAL,
        ts INTEGER NOT NULL
    );
    CREATE INDEX ai_messages_chat ON ai_messages(chat_id, id);
    CREATE TABLE ai_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        period_start INTEGER NOT NULL,
        period_end INTEGER NOT NULL,
        lang TEXT NOT NULL,
        text TEXT NOT NULL,
        data TEXT NOT NULL,
        by_ai INTEGER NOT NULL
    )
    """,
    # 7 : Alexa — liaison de compte (OAuth) et jetons de la skill privée
    """
    CREATE TABLE alexa_codes (
        code_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        redirect_uri TEXT NOT NULL,
        expires INTEGER NOT NULL
    );
    CREATE TABLE alexa_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        access_hash TEXT NOT NULL UNIQUE,
        refresh_hash TEXT NOT NULL UNIQUE,
        access_expires INTEGER NOT NULL,
        created INTEGER NOT NULL,
        last_used INTEGER
    )
    """,
    # 8 : fiabilité — sauvegardes, coupures Internet, mesures de débit
    """
    CREATE TABLE backups (
        id INTEGER PRIMARY KEY,
        ts INTEGER NOT NULL,
        trigger TEXT NOT NULL,       -- auto, manual
        actor TEXT,
        status TEXT NOT NULL,        -- ok, failed
        name TEXT,
        folder TEXT,
        bytes INTEGER,
        duration REAL,
        error TEXT
    );
    CREATE TABLE outages (
        id INTEGER PRIMARY KEY,
        began INTEGER NOT NULL,
        ended INTEGER,               -- NULL : coupure en cours
        last_seen INTEGER NOT NULL,  -- dernier relevé « coupé » (fin estimée si l'appli s'arrête entre-temps)
        kind TEXT NOT NULL,          -- wan_down, no_internet, local
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX outages_began ON outages(began);
    CREATE TABLE speed_samples (
        ts INTEGER PRIMARY KEY,
        mbps REAL,
        ping_ms REAL,
        slow INTEGER NOT NULL DEFAULT 0
    )
    """,
    # 9 : maison — consommation électrique par heure (prises qui mesurent la puissance)
    """
    CREATE TABLE energy_hourly (
        tid TEXT NOT NULL,
        hour INTEGER NOT NULL,       -- début de l'heure (horodatage)
        wh REAL NOT NULL DEFAULT 0,
        max_w REAL NOT NULL DEFAULT 0,
        n INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (tid, hour)
    )
    """,
    # 10 : capteurs (lot 9) — objets qui émettent des mesures (ESPHome…) et leurs valeurs
    """
    CREATE TABLE sensor_devices (
        mac TEXT PRIMARY KEY,
        kind TEXT NOT NULL,          -- connecteur : esphome
        host TEXT NOT NULL,          -- dernière adresse utilisée
        port INTEGER NOT NULL,
        name TEXT,                   -- nom annoncé par l'objet
        model TEXT,
        version TEXT,
        enabled INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'pending',   -- pending, online, offline, auth, error
        error TEXT,
        connected_at INTEGER,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL
    );
    CREATE TABLE sensors (
        id TEXT PRIMARY KEY,         -- mac/identifiant de l'entité
        mac TEXT NOT NULL REFERENCES sensor_devices(mac) ON DELETE CASCADE,
        key INTEGER NOT NULL,        -- clé numérique de l'entité côté objet (change à chaque micrologiciel)
        name TEXT NOT NULL,          -- nom annoncé
        label TEXT,                  -- nom choisi par l'utilisateur
        kind TEXT NOT NULL CHECK (kind IN ('binary','number','text')),
        unit TEXT,
        device_class TEXT,
        decimals INTEGER,
        hidden INTEGER NOT NULL DEFAULT 0,
        value TEXT,                  -- dernière valeur (JSON)
        value_ts INTEGER,
        changed_ts INTEGER
    );
    CREATE INDEX sensors_mac ON sensors(mac)
    """,
    # 11 : maison — temps de réponse des objets Tuya à chaque contrôle (suivi de la réactivité)
    """
    CREATE TABLE tuya_latency (
        tid TEXT NOT NULL,
        ts INTEGER NOT NULL,
        ms REAL,                     -- NULL : pas de réponse
        ok INTEGER NOT NULL,
        via TEXT NOT NULL DEFAULT 'poll'   -- poll = contrôle, connect = (re)connexion permanente
    );
    CREATE INDEX tuya_latency_tid_ts ON tuya_latency(tid, ts)
    """,
]


def _apply_pending_restore():
    """Restauration demandée : la sauvegarde préparée remplace la base avant son ouverture."""
    pending = config.DATA_DIR / "home-guardian.db.restore"
    if not pending.exists():
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for old in config.DATA_DIR.glob("home-guardian.db.before-restore-*"):
        old.unlink(missing_ok=True)
    for suffix in ("", "-wal", "-shm"):
        cur = config.DATA_DIR / f"home-guardian.db{suffix}"
        if cur.exists():
            cur.replace(config.DATA_DIR / f"home-guardian.db.before-restore-{stamp}{suffix}")
    pending.replace(config.DB_PATH)


def connect():
    global _conn
    with _lock:
        if _conn is None:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            _apply_pending_restore()
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA foreign_keys=ON")
            _conn.execute("PRAGMA synchronous=NORMAL")
            _migrate(_conn)
        return _conn


def close():
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def _migrate(conn):
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for i, sql in enumerate(MIGRATIONS[current:], start=current + 1):
        conn.execute("BEGIN")
        try:
            for statement in _split(sql):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version={i}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def _split(sql):
    return [s.strip() for s in sql.split(";") if s.strip()]


def q(sql, params=()):
    """Toutes les lignes, sous forme de dict."""
    with _lock:
        return [dict(r) for r in connect().execute(sql, params).fetchall()]


def one(sql, params=()):
    with _lock:
        r = connect().execute(sql, params).fetchone()
        return dict(r) if r else None


def run(sql, params=()):
    """INSERT / UPDATE / DELETE ; renvoie lastrowid (ou rowcount pour les mises à jour)."""
    with _lock:
        cur = connect().execute(sql, params)
        return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount


class transaction:
    """with db.transaction(): plusieurs écritures atomiques."""

    def __enter__(self):
        _lock.acquire()
        connect().execute("BEGIN IMMEDIATE")

    def __exit__(self, exc_type, *_):
        try:
            connect().execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            _lock.release()


# --- Réglages (valeurs JSON) ---------------------------------------------------
def get_setting(key, default=None):
    r = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key, value):
    run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)))


def now():
    return int(time.time())
