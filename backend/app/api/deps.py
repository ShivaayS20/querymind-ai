"""Shared request dependencies: the current user and dataset ownership checks."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text

from app.api.errors import ApiError
from app.api.security import decode_token
from app.config import get_settings
from app.db import app_engine

_bearer = HTTPBearer(auto_error=False)
DEMO_MESSAGE = "The demo is view-only."


@dataclass(frozen=True)
class User:
    user_id: int
    email: str
    visitor: str | None = None  # a public-demo visitor: view-only


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "authentication required")
    token = decode_token(credentials.credentials)
    if token is None:
        raise ApiError(401, "invalid or expired token")
    with app_engine().connect() as conn:
        row = conn.execute(
            text("SELECT user_id, email FROM meta.users WHERE user_id = :uid"),
            {"uid": token.user_id},
        ).one_or_none()
    if row is None:
        raise ApiError(401, "invalid or expired token")
    if token.visitor is not None and not get_settings().demo_mode:
        raise ApiError(401, "invalid or expired token")  # the demo was switched off
    return User(user_id=row.user_id, email=row.email, visitor=token.visitor)


CurrentUser = Annotated[User, Depends(current_user)]


def full_user(user: CurrentUser) -> User:
    if user.visitor is not None:
        raise ApiError(403, DEMO_MESSAGE)
    return user


# Required by every route that uploads, changes or deletes something.
FullUser = Annotated[User, Depends(full_user)]

DATASET_COLUMNS = """
    dataset_id, owner_user_id, name, source_profile, status, currency, coverage_start,
    coverage_end, complete_months, capabilities, error_message, created_at, ready_at
"""


def load_owned_dataset(dataset_id: int, user: User, *, require_ready: bool) -> dict[str, Any]:
    """The dataset row if `user` owns it: 404 if missing or not owned, 409 if not ready.

    The dataset_id comes from the request path and is checked here, through app_rw;
    it is never taken from LLM output.
    """
    with app_engine().connect() as conn:
        row = (
            conn.execute(
                text(
                    f"SELECT {DATASET_COLUMNS} FROM meta.datasets "
                    "WHERE dataset_id = :id AND owner_user_id = :uid"
                ),
                {"id": dataset_id, "uid": user.user_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise ApiError(404, "dataset not found")
    if require_ready and row["status"] != "ready":
        raise ApiError(409, "dataset is not ready", {"status": row["status"]})
    return dict(row)


def owned_dataset(require_ready: bool) -> Callable[..., dict[str, Any]]:
    """Dependency factory: `Depends(owned_dataset(require_ready=True))`."""

    def _dependency(dataset_id: int, user: CurrentUser) -> dict[str, Any]:
        return load_owned_dataset(dataset_id, user, require_ready=require_ready)

    return _dependency


AnyOwnedDataset = Annotated[dict[str, Any], Depends(owned_dataset(require_ready=False))]
ReadyDataset = Annotated[dict[str, Any], Depends(owned_dataset(require_ready=True))]
