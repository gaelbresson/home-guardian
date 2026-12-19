"""Auto-surveillance : home-guardian vérifie ce dont il dépend et prévient quand ça casse.

Toutes les 5 minutes, chaque contrôle rend {status: ok | off | warn | fail, code, values}.
Quand un contrôle se dégrade (ou revient à la normale), un événement « system.health » est publié :
la règle de départ « Problème de fonctionnement » l'envoie sur Telegram aux administrateurs.
"""

import asyncio
import logging
import shutil
import time

from .. import config, db, events, security

log = logging.getLogger("hg.health")
RANK = {"ok": 0, "off": 0, "warn": 1, "fail": 2}
FREEBOX_GRACE = 10 * 60
TUYA_SILENT = 24 * 3600
BACKUP_STALE = 36 * 3600
NOTIFY = {"freebox", "backup", "tuya", "alexa", "telegram", "disk"}     # « internet » a son propre journal


def _r(status, code="ok", **values):
    return {"status": status, "code": code, "values": values}


class Health:
    def __init__(self, app):
        self.app = app
        self.since: dict[str, float] = {}
        self.results: dict[str, dict] = {}
        self.checked = None
        self.task = None

    # ------------------------------------------------------------------ contrôles
    def freebox(self):
        fb = self.app.state.freebox
        if fb.state == "connected":
            self.since.pop("freebox", None)
            return _r("ok")
        start = self.since.setdefault("freebox", time.time())
        if fb.state in ("unpaired", "denied"):
            return _r("fail", fb.state)
        if time.time() - start < FREEBOX_GRACE:
            return _r("ok", "recovering")
        return _r("fail", "offline", minutes=int((time.time() - start) // 60))

    def backup(self):
        from . import backup
        st = backup.settings()
        if not st["enabled"]:
            return _r("off", "disabled")
        perms = self.app.state.freebox.permissions or {}
        if perms and perms.get("explorer") is False:
            return _r("fail", "no_permission")
        ok = backup.last_ok()
        last = db.one("SELECT * FROM backups ORDER BY id DESC LIMIT 1")
        if ok and time.time() - ok["ts"] < BACKUP_STALE:
            return _r("ok", "recent", ts=ok["ts"])
        if last and last["status"] == "failed":
            return _r("fail", "failed", error=last["error"], ts=ok["ts"] if ok else None)
        enabled_since = (db.get_setting("backup_enabled_at") or 0)
        if not ok and time.time() - enabled_since < BACKUP_STALE:
            return _r("ok", "waiting")
        return _r("fail", "stale", ts=ok["ts"] if ok else None)

    def tuya(self):
        from ..home import tuya_store
        now = db.now()
        silent = [tuya_store.display_name(d) for d in tuya_store.all_devices()
                  if d.get("key_enc") and not d["online"] and now - (d.get("last_ok") or d.get("updated") or now) > TUYA_SILENT]
        if not silent:
            return _r("ok")
        return _r("warn", "silent", n=len(silent), names=", ".join(sorted(silent)[:8]))

    def alexa(self):
        from ..alexa import oauth
        if not oauth.client_secret():
            return _r("off", "disabled")
        links = db.one("SELECT COUNT(*) AS n FROM alexa_tokens")["n"]
        fail = db.get_setting("alexa_auth_fail") or {}
        last = (db.get_setting("alexa_last") or {}).get("ts") or 0
        if fail.get("ts", 0) > max(last, time.time() - 86400):
            return _r("fail", "lambda" if fail.get("reason") == "lambda" else "token", ts=fail["ts"])
        if not links:
            return _r("warn", "unlinked") if db.get_setting("alexa_linked_once") else _r("off", "not_linked")
        if not db.get_setting("alexa_linked_once"):
            db.set_setting("alexa_linked_once", True)
        return _r("ok")

    def telegram(self):
        tg = self.app.state.telegram
        if not security.get_secret("telegram_token"):
            return _r("off", "disabled")
        if tg.state.get("status") == "error":
            return _r("warn", "error", error=(tg.state.get("error") or "")[:120])
        return _r("ok")

    def disk(self):
        try:
            free = shutil.disk_usage(config.DATA_DIR).free
        except OSError:
            return _r("ok")
        gb = round(free / 1e9, 1)
        return _r("warn", "low", gb=gb) if free < 1e9 else _r("ok", "ok", gb=gb)

    def internet(self):
        cur = db.one("SELECT began, kind FROM outages WHERE ended IS NULL ORDER BY id DESC LIMIT 1")
        return _r("fail", cur["kind"], since=cur["began"]) if cur else _r("ok")

    CHECKS = ("freebox", "internet", "backup", "tuya", "alexa", "telegram", "disk")

    # ------------------------------------------------------------------ cycle
    def run(self, publish=True):
        prev = db.get_setting("health_last") or {}
        out = {}
        for name in self.CHECKS:
            try:
                out[name] = getattr(self, name)()
            except Exception as e:
                log.exception("Contrôle %s", name)
                out[name] = _r("warn", "check_error", error=type(e).__name__)
        self.results, self.checked = out, db.now()
        if publish:
            for name, r in out.items():
                if name not in NOTIFY:
                    continue
                before = prev.get(name) or {"status": "ok", "code": "ok"}
                worse = RANK[r["status"]] > RANK[before["status"]] or (r["status"] != "ok" and r["status"] == before["status"]
                                                                       and r["code"] != before["code"] and RANK[r["status"]] > 0)
                if worse:
                    events.publish("system.health", {"check": name, **r}, "warning" if r["status"] == "fail" else "notice")
                elif RANK[before["status"]] > 0 and RANK[r["status"]] == 0:
                    events.publish("system.health", {"check": name, "status": "ok", "code": "recovered", "values": {}}, "notice")
        if publish:                     # une consultation de la page ne doit pas « consommer » une alerte
            db.set_setting("health_last", {k: {"status": v["status"], "code": v["code"]} for k, v in out.items()})
        return self.view()

    def view(self):
        worst = max((RANK[r["status"]] for r in self.results.values()), default=0)
        return {"checked": self.checked, "status": ("ok", "warn", "fail")[worst],
                "checks": [{"id": k, **v} for k, v in self.results.items()]}

    async def start(self):
        self.task = asyncio.create_task(self._loop(), name="health")

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _loop(self):
        await asyncio.sleep(120)
        while True:
            try:
                self.run()
            except Exception:
                log.exception("Auto-surveillance")
            await asyncio.sleep(300)
