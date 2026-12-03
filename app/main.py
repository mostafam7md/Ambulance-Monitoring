import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import auth, device, patients, ws
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.limits import MAX_BODY_BYTES
from app.db.session import engine
from app.realtime.manager import ConnectionManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings().require_jwt_secret()  # fail fast without a signing key
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Ambulance Patient Monitoring API", version="0.3.0", lifespan=lifespan,
                  max_body_size=MAX_BODY_BYTES)
    app.state.broadcaster = ConnectionManager()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_methods=["GET", "PATCH"],
        allow_headers=["Content-Type"],
        allow_credentials=False,  # the frontend is open: no cookies, no auth headers
        max_age=600,
    )
    install_error_handlers(app)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(device.router, prefix=API_PREFIX)
    app.include_router(patients.router, prefix=API_PREFIX)
    app.include_router(ws.router)

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
