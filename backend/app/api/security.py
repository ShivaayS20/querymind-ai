"""Password hashing (stdlib scrypt) and JWT (HS256) helpers."""

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from app.config import get_settings

# scrypt cost parameters: N=2^14, r=8, p=1 (~16 MiB of memory per hash).
_N, _R, _P, _DKLEN = 2**14, 8, 1, 32


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


@dataclass(frozen=True)
class TokenData:
    user_id: int
    visitor: str | None  # set on public-demo tokens, which are view-only


def visitor_id(address: str) -> str:
    """A keyed hash, so usage can be counted per visitor without storing the address."""
    key = get_settings().jwt_secret.get_secret_value().encode()
    return hmac.new(key, b"visitor:" + address.encode(), hashlib.sha256).hexdigest()[:24]


def create_token(user_id: int, visitor: str | None = None) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(hours=settings.jwt_expiry_hours),
    }
    if visitor is not None:
        payload["visitor"] = visitor
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def decode_token(token: str) -> TokenData | None:
    """Return the user and visitor, or None if the token is invalid or expired."""
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
        return TokenData(int(payload["sub"]), payload.get("visitor"))
    except (jwt.PyJWTError, ValueError):
        return None
