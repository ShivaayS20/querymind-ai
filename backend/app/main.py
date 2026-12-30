"""FastAPI entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.agent.schemas import intent_model
from app.api import ask, auth, datasets, evaluation, history, metrics, ml, rca
from app.api.deps import DEMO_MESSAGE
from app.api.errors import error_response, install_error_handlers
from app.api.security import decode_token
from app.config import get_settings
from app.db import analyst_engine, app_engine
from app.ingestion import runner as runner_module
from app.ingestion.runner import JobRunner
from app.metrics.registry import get_registry, sync_registry
from app.rca.templates import get_rca_templates

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # An invalid metric or RCA template (one failing sqlguard) stops startup here.
    sync_registry(get_registry())
    get_rca_templates()
    intent_model()  # the Intent schema's metric enum, built from the registry
    auth.seed_demo_user()
    runner = JobRunner()
    if get_settings().runner_enabled:
        runner_module.recover_stale_jobs()
        runner.start()
    yield
    await runner.stop()


app = FastAPI(
    title="QueryMind AI",
    version="0.1.0",
    lifespan=lifespan,
    # The interactive API docs are for development, not for a public demo.
    openapi_url=None if get_settings().demo_mode else "/openapi.json",
)
install_error_handlers(app)
app.include_router(auth.router)
app.include_router(datasets.router)
app.include_router(metrics.router)
app.include_router(rca.router)
app.include_router(ask.router)
app.include_router(history.router)
app.include_router(ml.router)
app.include_router(evaluation.router)

# Multipart framing overhead allowed on top of the file-size limit.
_MULTIPART_SLACK = 1024 * 1024


@app.middleware("http")
async def reject_oversized_uploads(request: Request, call_next):
    """Refuse an upload before reading its body: over the size limit, not signed in, or from a
    demo visitor. The routes check the last two again."""
    if request.method == "POST" and request.url.path in ("/api/datasets", "/api/datasets/preview"):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        data = decode_token(token) if scheme.lower() == "bearer" else None
        if data is None:
            return error_response(401, "authentication required")
        if data.visitor is not None:
            return error_response(403, DEMO_MESSAGE)
        declared = request.headers.get("content-length")
        limit = get_settings().upload_max_total_bytes + _MULTIPART_SLACK
        if declared and declared.isdigit() and int(declared) > limit:
            return error_response(413, "upload too large", {"max_total_bytes": limit})
    return await call_next(request)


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
