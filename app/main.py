"""home-guardian — point d'entrée de l'application."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, config, db, events, security
from .devices.service import DeviceService
from .freebox.client import Freebox
from .home.tuya import TuyaManager
from .network.checkup import Checkup, scheduler as checkup_scheduler
from .network.wifitest import WifiTester
from .auto import habits as auto_habits, presence as auto_presence
from .auto.engine import Engine
from .auto.telegram import Telegram
from .assistant import report as ai_report
from .reliability import backup as rel_backup
from .alexa import gateway as alexa_gateway
from .home.energy import Energy
from .home.vacation import Vacation
from .reliability.health import Health
from .reliability.outages import Monitor as OutageMonitor
from .sensors.connectors import SensorHub
from .home.car import CarService
from .routes import accounts, alexa as alexa_routes, sensors as sensors_routes, comfort as comfort_routes, reliability as reliability_routes, assistant as assistant_routes, auth_routes, auto as auto_routes, devices, home, importer, network, system

logging.basicConfig(level=config.LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("hg")
STATIC = Path(__file__).parent / "static"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


async def housekeeping():
    while True:
        await asyncio.sleep(3600)
        try:
            auth.purge_sessions()
            db.run("DELETE FROM invites WHERE expires < ?", (db.now() - 7 * 86400,))
            db.run("DELETE FROM events WHERE ts < ?", (db.now() - 400 * 86400,))
        except Exception:
            log.exception("Maintenance")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.MASTER_KEY:
        raise SystemExit("HG_MASTER_KEY manquante : lancez start.bat (ou voir README) pour la générer.")
    db.connect()
    if not security.master_key_check():
        raise SystemExit("HG_MASTER_KEY ne correspond pas aux secrets déjà enregistrés : "
                         "remettez la clé d'origine dans le fichier .env.")
    events.bind_loop(asyncio.get_running_loop())
    auth.init_startup_code()
    app.state.started = int(time.time())
    app.state.freebox = Freebox()
    app.state.devices = DeviceService(app.state.freebox)
    app.state.tuya = TuyaManager(app.state.freebox)
    app.state.checkup = Checkup(app.state.freebox, app.state.tuya)
    app.state.wifitest = WifiTester(app.state.freebox)
    app.state.telegram = Telegram()
    app.state.engine = Engine(app.state.freebox, app.state.tuya, app.state.checkup, app.state.telegram)
    app.state.telegram.engine = app.state.engine
    app.state.outages = OutageMonitor(app.state.freebox)
    app.state.health = Health(app)
    app.state.energy = Energy()
    app.state.vacation = Vacation(app.state.tuya, app.state.telegram)
    app.state.sensors = SensorHub()
    app.state.car = CarService()
    alexa_gateway.start()
    if not config.TESTING:
        await app.state.devices.start()
        await app.state.tuya.start()
        await app.state.freebox.start()
    tasks = [asyncio.create_task(housekeeping())]
    if not config.TESTING:
        tasks.append(asyncio.create_task(checkup_scheduler(app.state.checkup)))
        tasks.append(asyncio.create_task(auto_presence.loop()))
        tasks.append(asyncio.create_task(auto_habits.loop()))
        await app.state.engine.start()
        await app.state.telegram.start()
        tasks.append(asyncio.create_task(ai_report.scheduler(app)))
        tasks.append(asyncio.create_task(rel_backup.scheduler(app.state.freebox)))
        await app.state.outages.start()
        await app.state.health.start()
        await app.state.energy.start()
        await app.state.vacation.start()
        await app.state.sensors.start()
        await app.state.car.start()
    events.publish("system.started", {"version": config.VERSION})
    yield
    for t in tasks:
        t.cancel()
    await app.state.car.stop()
    await app.state.sensors.stop()
    await app.state.vacation.stop()
    await app.state.energy.stop()
    await app.state.health.stop()
    await app.state.outages.stop()
    await app.state.telegram.stop()
    await app.state.engine.stop()
    await app.state.tuya.stop()
    await app.state.devices.stop()
    await app.state.freebox.stop()
    db.close()


app = FastAPI(title="home-guardian", version=config.VERSION, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    # Requêtes d'un autre site (CSRF) : refusées pour toute action avec cookie de session
    if request.method in UNSAFE and request.url.path.startswith("/api/") \
            and not request.headers.get("authorization", "").lower().startswith("bearer "):
        origin = (request.headers.get("origin") or "").rstrip("/")
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        allowed = {f"http://{host}", f"https://{host}", *config.TRUSTED_ORIGINS}
        if origin and origin not in allowed:
            return JSONResponse({"detail": {"code": "origin_refused"}}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif request.url.path.startswith("/static/"):
        # sans cela le navigateur garde l'interface des heures sans redemander (cache heuristique) ;
        # no-cache : redemandé à chaque fois, 304 sans contenu s'il n'a pas changé (ETag)
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    fields = [".".join(str(x) for x in e.get("loc", [])[1:]) for e in exc.errors()]
    return JSONResponse({"detail": {"code": "invalid_value", "fields": fields}}, status_code=422)


for r in (auth_routes.router, accounts.router, system.router, devices.router, importer.router,
          home.router, home.me_router, comfort_routes.router, reliability_routes.router, network.router, auto_routes.router, assistant_routes.router,
          alexa_routes.router, sensors_routes.router):
    app.include_router(r)


@app.get("/sw.js")
def service_worker():
    # servi à la racine de l'appli pour couvrir toutes ses pages (portée du service worker)
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})
