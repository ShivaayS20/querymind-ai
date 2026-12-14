"""FastAPI entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.api import auth, datasets
from app.api.errors import install_error_handlers
from app.db import analyst_engine, app_engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    auth.seed_demo_user()
    yield


app = FastAPI(title="QueryMind AI", version="0.1.0", lifespan=lifespan)
install_error_handlers(app)
app.include_router(auth.router)
app.include_router(datasets.router)


def _check_engine(name: str, engine: Engine) -> str:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("health check failed for %s", name)
        return "error"
    return "ok"


@app.get("/api/health")
def health() -> JSONResponse:
    checks = {
        "app_rw": _check_engine("app_rw", app_engine()),
        "analyst_ro": _check_engine("analyst_ro", analyst_engine()),
    }
    healthy = all(status == "ok" for status in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "error", "databases": checks},
    )
