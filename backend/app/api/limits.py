"""Usage limits for a public deployment: wrong passwords and demo questions.

Wrong passwords are counted in memory (one API process, spec D4). Demo questions are counted
in meta.audit_runs, so a restart does not reset them.
"""

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Request
from sqlalchemy import text

from app.api.errors import ApiError
from app.config import get_settings
from app.db import app_engine

LOGIN_WINDOW_SECONDS = 15 * 60
_MAX_ADDRESSES = 10_000

_failures: dict[str, deque[float]] = defaultdict(deque)
_lock = Lock()


def client_address(request: Request) -> str:
    """The caller's address. X-Forwarded-For is read only as far as trusted proxies wrote it."""
    hops = get_settings().trusted_proxy_hops
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",")]
    if hops > 0 and len(forwarded) >= hops and forwarded[-hops]:
        return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def reset_login_failures() -> None:
    with _lock:
        _failures.clear()


def check_login_allowed(address: str) -> None:
    cutoff = time.monotonic() - LOGIN_WINDOW_SECONDS
    with _lock:
        recent = _failures.get(address)
        while recent and recent[0] < cutoff:
            recent.popleft()
        blocked = recent is not None and len(recent) >= get_settings().login_max_failures
    if blocked:
        raise ApiError(429, "too many wrong passwords; try again in 15 minutes")


def record_login_failure(address: str) -> None:
    with _lock:
        if len(_failures) >= _MAX_ADDRESSES and address not in _failures:
            _failures.clear()  # a flood of addresses must not use up the memory
        _failures[address].append(time.monotonic())


def check_demo_questions(visitor: str) -> None:
    """Refuse a demo question over the visitor's or the whole demo's daily limit (UTC days)."""
    settings = get_settings()
    with app_engine().connect() as conn:
        mine, everyone = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE visitor = :v), count(*) FROM meta.audit_runs "
                "WHERE visitor IS NOT NULL "
                "AND started_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
            ),
            {"v": visitor},
        ).one()
    if mine >= settings.demo_questions_per_visitor:
        raise ApiError(
            429,
            f"You have used today's {settings.demo_questions_per_visitor} demo questions. "
            "The other pages still work.",
        )
    if everyone >= settings.demo_questions_per_day:
        raise ApiError(
            429, "The demo's AI questions for today are used up. The other pages still work."
        )
