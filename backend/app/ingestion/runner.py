"""The ingestion job runner (spec 6.3).

Jobs live in meta.ingestion_jobs, so they survive restarts. The runner is started by the
FastAPI lifespan and polls. Each poll recovers stale jobs, then claims at most one queued
job with FOR UPDATE SKIP LOCKED and runs its stages in a worker thread while a heartbeat
thread keeps `heartbeat_at` fresh.
"""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import text

from app.config import get_settings
from app.db import app_engine
from app.ingestion import staging
from app.ingestion.errors import DeterministicIngestionError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    job_id: int
    dataset_id: int
    attempt: int
    max_attempts: int


# --------------------------------------------------------------------------- stages


def stage_load_staging(job: Job) -> None:
    staging.load_staging(job.dataset_id)


def stage_validate(job: Job) -> None:
    from app.ingestion.validate import validate

    validate(job.dataset_id)


def stage_load_core(job: Job) -> None:
    from app.ingestion.load_core import load_core

    # load_core marks the dataset ready and the job succeeded in its own transaction.
    load_core(job.dataset_id, job.job_id, job.attempt)


# (stage name, dataset status while it runs, function)
STAGES: list[tuple[str, str, Callable[[Job], None]]] = [
    ("load_staging", "validating", stage_load_staging),
    ("validate", "validating", stage_validate),
    ("load_core", "loading", stage_load_core),
]


# --------------------------------------------------------------------------- job state


def recover_stale_jobs() -> tuple[int, int]:
    """Requeue (attempt < max) or fail running jobs whose heartbeat is too old."""
    stale_after = get_settings().runner_stale_after_seconds
    with app_engine().begin() as conn:
        requeued = conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'queued', updated_at = now() "
                "WHERE status = 'running' AND attempt < max_attempts "
                "AND heartbeat_at < now() - make_interval(secs => :s) RETURNING job_id"
            ),
            {"s": stale_after},
        ).all()
        failed = conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'failed', finished_at = now(), "
                "updated_at = now(), error_message = 'interrupted repeatedly' "
                "WHERE status = 'running' AND attempt >= max_attempts "
                "AND heartbeat_at < now() - make_interval(secs => :s) RETURNING dataset_id"
            ),
            {"s": stale_after},
        ).all()
        for row in failed:
            conn.execute(
                text(
                    "UPDATE meta.datasets SET status = 'failed', "
                    "error_message = 'ingestion interrupted repeatedly' WHERE dataset_id = :ds"
                ),
                {"ds": row.dataset_id},
            )
    if requeued or failed:
        logger.warning("stale jobs: %d requeued, %d failed", len(requeued), len(failed))
    return len(requeued), len(failed)


def claim_job() -> Job | None:
    with app_engine().begin() as conn:
        row = conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'running', attempt = attempt + 1, "
                "started_at = now(), heartbeat_at = now(), updated_at = now(), "
                "error_message = NULL "
                "WHERE job_id = ("
                "  SELECT job_id FROM meta.ingestion_jobs WHERE status = 'queued' "
                "  ORDER BY created_at, job_id FOR UPDATE SKIP LOCKED LIMIT 1"
                ") RETURNING job_id, dataset_id, attempt, max_attempts"
            )
        ).one_or_none()
    return Job(*row) if row else None


def _set_stage(job: Job, stage: str, dataset_status: str) -> None:
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET stage = :stage, updated_at = now() "
                "WHERE job_id = :id AND status = 'running' AND attempt = :attempt"
            ),
            {"stage": stage, "id": job.job_id, "attempt": job.attempt},
        )
        conn.execute(
            text(
                "UPDATE meta.datasets SET status = :st, error_message = NULL WHERE dataset_id = :ds"
            ),
            {"st": dataset_status, "ds": job.dataset_id},
        )


def _fail(job: Job, message: str) -> None:
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'failed', error_message = :msg, "
                "finished_at = now(), updated_at = now() "
                "WHERE job_id = :id AND status = 'running' AND attempt = :attempt"
            ),
            {"msg": message, "id": job.job_id, "attempt": job.attempt},
        )
        conn.execute(
            text(
                "UPDATE meta.datasets SET status = 'failed', error_message = :msg "
                "WHERE dataset_id = :ds"
            ),
            {"msg": message, "ds": job.dataset_id},
        )
        staging.delete_staging_rows(conn, job.dataset_id)


def _requeue(job: Job, message: str) -> None:
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE meta.ingestion_jobs SET status = 'queued', error_message = :msg, "
                "updated_at = now() WHERE job_id = :id AND status = 'running' AND attempt = :a"
            ),
            {"msg": message, "id": job.job_id, "a": job.attempt},
        )


def _heartbeat_loop(job: Job, stop: threading.Event, every: float) -> None:
    while not stop.wait(every):
        try:
            with app_engine().begin() as conn:
                conn.execute(
                    text(
                        "UPDATE meta.ingestion_jobs SET heartbeat_at = now() "
                        "WHERE job_id = :id AND status = 'running' AND attempt = :a"
                    ),
                    {"id": job.job_id, "a": job.attempt},
                )
        except Exception:  # a missed heartbeat must not kill the job
            logger.exception("heartbeat failed for job %s", job.job_id)


def process_job(job: Job) -> None:
    """Run every stage of a claimed job; record failure or requeue as appropriate."""
    stop = threading.Event()
    beat = threading.Thread(
        target=_heartbeat_loop,
        args=(job, stop, get_settings().runner_heartbeat_seconds),
        daemon=True,
    )
    beat.start()
    stage = None
    try:
        for stage, dataset_status, fn in STAGES:
            _set_stage(job, stage, dataset_status)
            fn(job)
    except (DeterministicIngestionError, NotImplementedError) as exc:
        logger.warning("job %s failed at %s: %s", job.job_id, stage, exc)
        _fail(job, f"{stage}: {exc}")
    except Exception as exc:
        logger.exception("job %s errored at %s (attempt %s)", job.job_id, stage, job.attempt)
        message = f"{stage}: {type(exc).__name__}: {exc}"
        if job.attempt < job.max_attempts:
            _requeue(job, message)
        else:
            _fail(job, f"failed after {job.attempt} attempts: {message}")
    finally:
        stop.set()
        beat.join(timeout=5)


def run_once() -> bool:
    """Recover stale jobs, then claim and process at most one job. True if one ran."""
    recover_stale_jobs()
    job = claim_job()
    if job is None:
        return False
    process_job(job)
    return True


# --------------------------------------------------------------------------- lifecycle


class JobRunner:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()

    async def _loop(self) -> None:
        poll = get_settings().runner_poll_seconds
        while not self._stopping.is_set():
            try:
                ran = await asyncio.to_thread(run_once)
            except Exception:
                logger.exception("job runner poll failed")
                ran = False
            if not ran:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=poll)

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="ingestion-runner")

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            # A job in progress keeps running in its thread; if the process exits, its
            # heartbeat goes stale and the next start requeues it.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(self._task), timeout=2)
