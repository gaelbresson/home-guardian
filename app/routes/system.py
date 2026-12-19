"""Freebox (association, état), fil d'événements, flux temps réel, état du système."""

import asyncio
import json
import os

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from .. import auth, config, db, events
from ..auth import AuthError, Principal
from ..freebox.client import FreeboxError

router = APIRouter(prefix="/api")


def fbx(request: Request):
    return request.app.state.freebox


# --- Freebox -----------------------------------------------------------------
@router.get("/freebox/status")
def freebox_status(request: Request, p: Principal = Depends(auth.member)):
    st = fbx(request).status()
    if not p.is_admin:
        st = {k: st[k] for k in ("state", "realtime", "model")}
    return st


@router.post("/freebox/pair")
async def freebox_pair(request: Request, p: Principal = Depends(auth.sudo_admin)):
    try:
        status = await fbx(request).pair_start()
    except FreeboxError as e:
        raise AuthError(502, "freebox_error", message=str(e))
    events.audit(p.name, p.via, "freebox.pair_request", None, ip=auth.client_ip(request))
    return {"status": status}


@router.delete("/freebox/pair")
def freebox_unpair(request: Request, p: Principal = Depends(auth.sudo_admin)):
    fbx(request).unpair()
    events.audit(p.name, p.via, "freebox.unpair", None, ip=auth.client_ip(request))
    return {"ok": True}


# --- Événements --------------------------------------------------------------
@router.get("/events")
def list_events(before: int | None = None, limit: int = 100, device: str | None = None,
                types: str | None = None, severity: str | None = None, p: Principal = Depends(auth.member)):
    return events.recent(limit, before, device, types.split(",") if types else None, severity)


@router.get("/stream")
async def stream(request: Request, p: Principal = Depends(auth.member)):
    """Flux Server-Sent Events : événements et changements d'état, poussés en direct."""
    q = events.open_stream()

    async def gen():
        try:
            yield "retry: 5000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.close_stream(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# --- Système -------------------------------------------------------------------
@router.get("/system/status")
def system_status(request: Request, p: Principal = Depends(auth.admin)):
    size = sum(os.path.getsize(f) for f in config.DATA_DIR.glob("home-guardian.db*") if f.exists())
    return {
        "version": config.VERSION, "db_bytes": size,
        "counts": {t: db.one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
                   for t in ("users", "sessions", "events", "audit")},
        "freebox": fbx(request).status(),
        "started": request.app.state.started,
    }
