"""API fiabilité : sauvegardes, journal des coupures Internet, auto-surveillance."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import auth, db, events
from ..auth import AuthError, Principal
from ..freebox.client import FreeboxError
from ..reliability import backup, outages

router = APIRouter(prefix="/api")


def _berr(e: backup.BackupError, status=400):
    return AuthError(status, str(e))


# ==========================================================================
# Sauvegardes (administrateurs)
# ==========================================================================
@router.get("/backup")
async def backup_state(request: Request, p: Principal = Depends(auth.admin)):
    fb = request.app.state.freebox
    remote, remote_error = [], None
    st = backup.settings()
    if st["folder"] and fb.state == "connected":
        try:
            remote = await backup.remote_list(fb)
        except backup.BackupError as e:
            remote_error = str(e)
    return {"settings": st, "history": backup.history(), "last_ok": backup.last_ok(), "remote": remote,
            "remote_error": remote_error, "freebox": fb.state, "permission": (fb.permissions or {}).get("explorer"),
            "running": backup._running.locked()}


class BackupSettings(BaseModel):
    enabled: bool = False
    folder: str = Field("", max_length=300)
    hour: int = Field(3, ge=0, le=23)
    keep: int = Field(14, ge=1, le=90)


@router.put("/backup/settings")
def backup_settings(body: BackupSettings, request: Request, p: Principal = Depends(auth.admin)):
    before = backup.settings()
    try:
        s = backup.save_settings(body.enabled, body.folder, body.hour, body.keep)
    except backup.BackupError as e:
        raise _berr(e)
    if s["enabled"] and not before["enabled"]:
        db.set_setting("backup_enabled_at", db.now())
    events.audit(p.name, p.via, "backup.settings", None, s, ip=auth.client_ip(request))
    return s


@router.get("/backup/folders")
async def backup_folders(request: Request, path: str = "/", p: Principal = Depends(auth.admin)):
    fb = request.app.state.freebox
    if fb.state != "connected":
        raise AuthError(503, "freebox_offline")
    if not path.startswith("/") or ".." in path.split("/"):
        raise AuthError(400, "invalid_value", field="path")
    try:
        items = await fb.ls(path)
    except FreeboxError as e:
        raise _berr(backup._fb_error(e), 502)
    return {"path": path, "dirs": sorted((f["name"] for f in items if f.get("type") == "dir"), key=str.lower)}


@router.post("/backup/run")
async def backup_run(request: Request, p: Principal = Depends(auth.admin)):
    try:
        r = await backup.run(request.app.state.freebox, "manual", p.name)
    except backup.BackupError as e:
        raise _berr(e, 409)
    events.audit(p.name, p.via, "backup.run", r["name"], {"status": r["status"], "error": r["error"]},
                 result="ok" if r["status"] == "ok" else "failed", ip=auth.client_ip(request))
    return r


def _attachment(data: bytes, name: str):
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/backup/file/{name}")
async def backup_file(name: str, request: Request, p: Principal = Depends(auth.admin)):
    if not backup.NAME_RE.match(name):
        raise AuthError(400, "invalid_value", field="name")
    try:
        data = await request.app.state.freebox.download(f"{backup.settings()['folder']}/{name}")
    except FreeboxError as e:
        raise _berr(backup._fb_error(e), 502)
    events.audit(p.name, p.via, "backup.download", name, ip=auth.client_ip(request))
    return _attachment(data, name)


@router.get("/backup/now")
async def backup_now(request: Request, p: Principal = Depends(auth.admin)):
    """Sauvegarde fraîche téléchargée directement (même chiffrement), sans passer par la Freebox."""
    import asyncio
    data = backup.pack(await asyncio.to_thread(backup.snapshot_bytes))
    events.audit(p.name, p.via, "backup.download", "now", ip=auth.client_ip(request))
    return _attachment(data, backup.file_name())


def _restore(blob, request, p, source):
    try:
        info = backup.prepare_restore(blob)
    except backup.BackupError as e:
        events.audit(p.name, p.via, "backup.restore", source, {"error": str(e)}, result="failed", ip=auth.client_ip(request))
        raise _berr(e, 422)
    events.audit(p.name, p.via, "backup.restore", source, info, ip=auth.client_ip(request))
    events.publish("backup.restored", {"by": p.name, "source": source, "created": info.get("created")}, "warning")
    backup.restart_soon()
    return {"ok": True, "restarting": True, **info}


class RestoreIn(BaseModel):
    name: str = Field(max_length=80)


@router.post("/backup/restore")
async def backup_restore(body: RestoreIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    if not backup.NAME_RE.match(body.name):
        raise AuthError(400, "invalid_value", field="name")
    try:
        blob = await request.app.state.freebox.download(f"{backup.settings()['folder']}/{body.name}")
    except FreeboxError as e:
        raise _berr(backup._fb_error(e), 502)
    return _restore(blob, request, p, body.name)


@router.post("/backup/restore-file")
async def backup_restore_file(request: Request, p: Principal = Depends(auth.sudo_admin)):
    blob = await request.body()
    if not blob:
        raise AuthError(400, "backup_invalid")
    return _restore(blob, request, p, "fichier")


# ==========================================================================
# Journal des coupures (tous les comptes ; réglages : administrateurs)
# ==========================================================================
@router.get("/network/outages")
def outages_journal(request: Request, days: int = 30, p: Principal = Depends(auth.member)):
    days = max(1, min(days, 400))
    mon = request.app.state.outages
    return {**outages.journal(days), "now": mon.last, "settings": outages.settings() if p.is_admin else None}


@router.get("/network/outages.csv")
def outages_csv(request: Request, days: int = 90, p: Principal = Depends(auth.member)):
    data = outages.to_csv(max(1, min(days, 400)), p.user["lang"])
    return Response(data.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="coupures-internet.csv"'})


class OutageSettings(BaseModel):
    speed_every_h: int = Field(2, ge=0, le=24)


@router.put("/network/outages/settings")
def outages_settings(body: OutageSettings, request: Request, p: Principal = Depends(auth.admin)):
    s = outages.save_settings(body.speed_every_h)
    events.audit(p.name, p.via, "outages.settings", None, s, ip=auth.client_ip(request))
    return s


@router.post("/network/outages/speed")
async def outages_speed(request: Request, p: Principal = Depends(auth.admin)):
    return await request.app.state.outages.sample()


# ==========================================================================
# Auto-surveillance (administrateurs)
# ==========================================================================
@router.get("/system/health")
def health(request: Request, p: Principal = Depends(auth.admin)):
    h = request.app.state.health
    return h.view() if h.checked else h.run(publish=False)


@router.post("/system/health")
def health_now(request: Request, p: Principal = Depends(auth.admin)):
    return request.app.state.health.run()
