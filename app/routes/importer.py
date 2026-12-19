"""API de l'assistant d'import (administrateurs)."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from .. import auth, importer
from ..auth import Principal

router = APIRouter(prefix="/api")


@router.get("/import/preview")
def preview(p: Principal = Depends(auth.admin)):
    return importer.preview()


class RunIn(BaseModel):
    home_hub: bool = True
    freebox_audit: bool = True


@router.post("/import/run")
def run(body: RunIn, request: Request, p: Principal = Depends(auth.sudo_admin)):
    return importer.run(p.name, body.home_hub, body.freebox_audit)
