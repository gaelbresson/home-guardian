"""Sauvegarde chiffrée de la base vers le disque de la Freebox, rotation et restauration.

Fichier « .hgbak » : une ligne d'en-tête lisible (format, date, version du schéma), puis la base
compressée et chiffrée avec la clé maître (Fernet : AES + HMAC). Sans le fichier .env, une
sauvegarde est donc illisible — c'est voulu : la clé maître se garde à part, hors du PC.

La restauration prépare « home-guardian.db.restore » puis redémarre l'application : la base est
remplacée avant d'être rouverte, l'ancienne est gardée à côté (« .before-restore-… »).
"""

import asyncio
import gzip
import json
import logging
import os
import re
import signal
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .. import config, db, events, security
from ..freebox.client import FreeboxError

log = logging.getLogger("hg.backup")
MAGIC = b"HGBAK1"
NAME_RE = re.compile(r"^home-guardian-(\d{8})-(\d{4})\.hgbak$")
MAX_BYTES = 300 * 1048576


class BackupError(Exception):
    """Code d'erreur traduit par l'interface (backup_…)."""


# ==========================================================================
# Réglages
# ==========================================================================
def settings():
    s = db.get_setting("backup") or {}
    return {"enabled": bool(s.get("enabled", False)), "folder": s.get("folder") or "",
            "hour": int(s.get("hour", 3)), "keep": int(s.get("keep", 14))}


def save_settings(enabled, folder, hour, keep):
    folder = (folder or "").strip()
    if folder and (not folder.startswith("/") or ".." in folder.split("/") or len(folder) > 300):
        raise BackupError("backup_bad_folder")
    s = {"enabled": bool(enabled) and bool(folder), "folder": folder.rstrip("/") or "",
         "hour": max(0, min(int(hour), 23)), "keep": max(1, min(int(keep), 90))}
    db.set_setting("backup", s)
    return s


# ==========================================================================
# Fabrication / lecture d'un fichier de sauvegarde
# ==========================================================================
def snapshot_bytes() -> bytes:
    """Copie cohérente de la base (API de sauvegarde SQLite), même pendant les écritures."""
    fd, tmp = tempfile.mkstemp(prefix="hg-snap-", suffix=".db", dir=str(config.DATA_DIR))
    os.close(fd)
    try:
        with db._lock:
            dst = sqlite3.connect(tmp)
            try:
                db.connect().backup(dst)
            finally:
                dst.close()
        return Path(tmp).read_bytes()
    finally:
        Path(tmp).unlink(missing_ok=True)


def pack(raw: bytes) -> bytes:
    uv = db.one("PRAGMA user_version")
    head = {"format": 1, "created": db.now(), "schema": list(uv.values())[0] if uv else None, "app": config.VERSION}
    token = security.fernet().encrypt(gzip.compress(raw, 6))
    return MAGIC + b" " + json.dumps(head).encode() + b"\n" + token


def unpack(blob: bytes) -> tuple[dict, bytes]:
    """(en-tête, base SQLite en clair). BackupError si le fichier est invalide ou la clé différente."""
    if not blob.startswith(MAGIC + b" ") or b"\n" not in blob[:2000]:
        raise BackupError("backup_invalid")
    line, token = blob.split(b"\n", 1)
    try:
        head = json.loads(line[len(MAGIC) + 1:])
    except ValueError:
        raise BackupError("backup_invalid")
    from cryptography.fernet import InvalidToken
    try:
        raw = gzip.decompress(security.fernet().decrypt(token.strip()))
    except InvalidToken:
        raise BackupError("backup_wrong_key")
    except OSError:
        raise BackupError("backup_invalid")
    return head, raw


def verify_db(path) -> dict:
    """Contrôle d'une base à restaurer : intégrité, schéma connu, au moins un administrateur."""
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("backup_corrupt")
            schema = c.execute("PRAGMA user_version").fetchone()[0]
            if schema > len(db.MIGRATIONS):
                raise BackupError("backup_too_new")
            admins = c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]
            if not admins:
                raise BackupError("backup_no_admin")
            return {"schema": schema, "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0]}
        finally:
            c.close()
    except sqlite3.DatabaseError:
        raise BackupError("backup_corrupt")


def file_name(ts=None):
    return datetime.fromtimestamp(ts or time.time()).strftime("home-guardian-%Y%m%d-%H%M.hgbak")


# ==========================================================================
# Freebox : envoi, liste, rotation, lecture
# ==========================================================================
def _fb_error(e: FreeboxError):
    code = getattr(e, "code", None) or ""
    if code in ("access_denied", "insufficient_rights") or "rights" in str(e).lower() or "permission" in str(e).lower():
        return BackupError("backup_no_permission")
    if code == "unreachable":
        return BackupError("backup_freebox_unreachable")
    return BackupError("backup_freebox_error")


async def remote_list(fb, folder=None):
    folder = folder or settings()["folder"]
    if not folder:
        return []
    try:
        files = await fb.ls(folder)
    except FreeboxError as e:
        if (getattr(e, "code", "") or "") in ("path_not_found", "not_found", "noent"):
            return []
        raise _fb_error(e)
    out = [{"name": f["name"], "size": f["size"], "ts": f.get("modification")}
           for f in files if f.get("type") == "file" and NAME_RE.match(f["name"] or "")]
    return sorted(out, key=lambda f: f["name"], reverse=True)


async def _ensure_folder(fb, folder):
    parent, _, name = folder.rstrip("/").rpartition("/")
    parent = parent or "/"
    try:
        names = {f["name"] for f in await fb.ls(parent) if f.get("type") == "dir"}
    except FreeboxError as e:
        raise _fb_error(e)
    if name not in names:
        if parent == "/":
            raise BackupError("backup_bad_folder")       # on ne crée pas de disque
        try:
            await fb.mkdir(parent, name)
        except FreeboxError as e:
            raise _fb_error(e)


async def rotate(fb, folder, keep):
    files = await remote_list(fb, folder)
    old = [f"{folder}/{f['name']}" for f in files[keep:]]
    if old:
        try:
            await fb.rm(old)
        except FreeboxError as e:
            log.warning("Rotation des sauvegardes : %s", e)
    return len(old)


_running = asyncio.Lock()


async def run(fb, trigger="auto", actor=None):
    """Une sauvegarde complète. Renvoie la ligne d'historique (status ok/failed)."""
    st = settings()
    t0 = time.time()
    name, size, err = file_name(), None, None
    if _running.locked():
        raise BackupError("backup_busy")
    async with _running:
        try:
            if not st["folder"]:
                raise BackupError("backup_no_folder")
            if fb.state != "connected":
                raise BackupError("backup_freebox_unreachable")
            data = pack(await asyncio.to_thread(snapshot_bytes))
            size = len(data)
            await _ensure_folder(fb, st["folder"])
            try:
                await fb.upload(st["folder"], name, data)
            except FreeboxError as e:
                raise _fb_error(e)
            await rotate(fb, st["folder"], st["keep"])
        except BackupError as e:
            err = str(e)
        except Exception as e:
            log.exception("Sauvegarde")
            err = "backup_failed"
    dur = round(time.time() - t0, 1)
    bid = db.run("INSERT INTO backups(ts, trigger, actor, status, name, folder, bytes, duration, error) VALUES(?,?,?,?,?,?,?,?,?)",
                 (db.now(), trigger, actor, "failed" if err else "ok", name, st["folder"], size, dur, err))
    db.run("DELETE FROM backups WHERE id NOT IN (SELECT id FROM backups ORDER BY id DESC LIMIT 200)")
    if err:
        events.publish("backup.failed", {"error": err, "folder": st["folder"]}, "warning")
    else:
        events.publish("backup.done", {"name": name, "bytes": size, "folder": st["folder"]}, "info")
    return db.one("SELECT * FROM backups WHERE id=?", (bid,))


def history(limit=30):
    return db.q("SELECT * FROM backups ORDER BY id DESC LIMIT ?", (limit,))


def last_ok():
    return db.one("SELECT * FROM backups WHERE status='ok' ORDER BY id DESC LIMIT 1")


# ==========================================================================
# Restauration
# ==========================================================================
def prepare_restore(blob: bytes) -> dict:
    """Vérifie la sauvegarde et la met en attente ; la base sera remplacée au redémarrage."""
    if len(blob) > MAX_BYTES:
        raise BackupError("backup_too_big")
    head, raw = unpack(blob)
    fd, tmp = tempfile.mkstemp(prefix="hg-restore-", suffix=".db", dir=str(config.DATA_DIR))
    os.close(fd)
    try:
        Path(tmp).write_bytes(raw)
        info = verify_db(tmp)
        Path(tmp).replace(config.DATA_DIR / "home-guardian.db.restore")
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {**info, "created": head.get("created")}


def restart_soon(delay=1.5):
    """Arrêt propre : Docker (restart: unless-stopped) relance le conteneur sur la base restaurée."""
    if config.TESTING:
        return
    asyncio.get_running_loop().call_later(delay, os.kill, os.getpid(), signal.SIGTERM)


# ==========================================================================
# Planification
# ==========================================================================
async def scheduler(fb):
    """Chaque nuit à l'heure choisie ; nouvel essai toutes les 30 min en cas d'échec (3 au plus)."""
    await asyncio.sleep(90)
    while True:
        try:
            st = settings()
            now = datetime.now()
            if st["enabled"] and st["folder"] and now.hour >= st["hour"]:
                start_day = int(datetime(now.year, now.month, now.day).timestamp())
                today = db.q("SELECT status, ts FROM backups WHERE trigger='auto' AND ts>=? ORDER BY id", (start_day,))
                ok = any(r["status"] == "ok" for r in today)
                fails = [r for r in today if r["status"] == "failed"]
                if not ok and len(fails) < 3 and (not fails or time.time() - fails[-1]["ts"] > 1800):
                    await run(fb, "auto", "home-guardian")
        except Exception:
            log.exception("Planification des sauvegardes")
        await asyncio.sleep(300)
