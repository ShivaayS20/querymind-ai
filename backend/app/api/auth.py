"""POST /api/auth/login and GET /api/auth/me, the public demo's
password-free entry, and the demo-user seed."""

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import CurrentUser
from app.api.errors import ApiError
from app.api.limits import check_login_allowed, client_address, record_login_failure
from app.api.security import create_token, hash_password, verify_password, visitor_id
from app.config import get_settings
from app.db import app_engine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    user_id: int
    email: str
    read_only: bool


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest, request: Request) -> LoginResponse:
    address = client_address(request)
    check_login_allowed(address)
    with app_engine().connect() as conn:
        row = conn.execute(
            text("SELECT user_id, password_hash FROM meta.users WHERE email = :email"),
            {"email": body.email.strip().lower()},
        ).one_or_none()
    # Same message whether the email or the password is wrong.
    if row is None or not verify_password(body.password, row.password_hash):
        record_login_failure(address)
        raise ApiError(401, "invalid email or password")
    return LoginResponse(access_token=create_token(row.user_id))


@router.get("/options")
def options() -> dict[str, bool]:
    """What the sign-in page may offer."""
    return {"demo": get_settings().demo_mode}


@router.post("/demo", response_model=LoginResponse)
def demo(request: Request) -> LoginResponse:
    """A view-only token on the demo user's datasets, without a password."""
    settings = get_settings()
    if not settings.demo_mode:
        raise ApiError(404, "the demo is not available")
    with app_engine().connect() as conn:
        user_id = conn.execute(
            text("SELECT user_id FROM meta.users WHERE email = :email"),
            {"email": settings.demo_email.strip().lower()},
        ).scalar_one_or_none()
    if user_id is None:
        raise ApiError(404, "the demo is not available")
    return LoginResponse(access_token=create_token(user_id, visitor_id(client_address(request))))


@router.get("/me", response_model=MeResponse)
def me(user: CurrentUser) -> MeResponse:
    return MeResponse(user_id=user.user_id, email=user.email, read_only=user.visitor is not None)


def seed_demo_user() -> None:
    """Create the demo user from DEMO_EMAIL / DEMO_PASSWORD if it does not exist yet."""
    settings = get_settings()
    password = settings.demo_password.get_secret_value()
    if not settings.demo_email or not password:
        logger.warning("DEMO_EMAIL / DEMO_PASSWORD not set; no demo user seeded")
        return
    with app_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO meta.users (email, password_hash) VALUES (:email, :hash) "
                "ON CONFLICT (email) DO NOTHING"
            ),
            {"email": settings.demo_email.strip().lower(), "hash": hash_password(password)},
        )
