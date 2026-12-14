"""Helpers shared by the tests: database lifecycle, role URLs, seeding and error checks."""

import uuid
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


def role_urls() -> dict[str, str]:
    settings = get_settings()
    if not settings.database_url_owner:
        raise RuntimeError("DATABASE_URL_OWNER must be set to run the tests")
    return {
        "owner": settings.database_url_owner,
        "app": settings.database_url_app,
        "analyst": settings.database_url_analyst,
    }


def url_for_database(url: str, database: str) -> str:
    return make_url(url).set(database=database).render_as_string(hide_password=False)


def run_migrations(owner_url: str) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["url"] = owner_url
    command.upgrade(cfg, "head")


def _admin_engine() -> Engine:
    # CREATE/DROP DATABASE cannot run inside a transaction.
    return create_engine(role_urls()["owner"], poolclass=NullPool, isolation_level="AUTOCOMMIT")


def create_empty_database() -> str:
    name = f"qm_test_{uuid.uuid4().hex[:12]}"
    engine = _admin_engine()
    with engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine.dispose()
    return name


def drop_database(name: str) -> None:
    engine = _admin_engine()
    with engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    engine.dispose()


def bind_dataset(conn: Connection, dataset_id: int) -> None:
    """Bind the RLS context for the current transaction only (SET LOCAL semantics)."""
    conn.execute(
        text("SELECT set_config('app.dataset_id', :dataset_id, true)"),
        {"dataset_id": str(dataset_id)},
    )


def create_dataset(conn: Connection, name: str = "test") -> int:
    """Insert a user and a dataset through meta (no RLS) and return the dataset_id."""
    user_id = conn.execute(
        text(
            "INSERT INTO meta.users (email, password_hash) "
            "VALUES (:email, 'x') RETURNING user_id"
        ),
        {"email": f"{uuid.uuid4().hex}@example.test"},
    ).scalar_one()
    return conn.execute(
        text(
            "INSERT INTO meta.datasets (owner_user_id, name) "
            "VALUES (:user_id, :name) RETURNING dataset_id"
        ),
        {"user_id": user_id, "name": name},
    ).scalar_one()


def add_customer(conn: Connection, dataset_id: int, customer_id: str, state: str = "SP") -> None:
    bind_dataset(conn, dataset_id)
    conn.execute(
        text(
            "INSERT INTO core.customers (dataset_id, customer_id, state) "
            "VALUES (:ds, :cid, :state)"
        ),
        {"ds": dataset_id, "cid": customer_id, "state": state},
    )


def add_order(
    conn: Connection,
    dataset_id: int,
    order_id: str,
    customer_id: str,
    status: str = "delivered",
) -> None:
    bind_dataset(conn, dataset_id)
    conn.execute(
        text(
            "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at) "
            "VALUES (:ds, :oid, :cid, :status, TIMESTAMP '2018-01-15 10:00:00')"
        ),
        {"ds": dataset_id, "oid": order_id, "cid": customer_id, "status": status},
    )


def add_product(conn: Connection, dataset_id: int, product_id: str) -> None:
    bind_dataset(conn, dataset_id)
    conn.execute(
        text(
            "INSERT INTO core.products (dataset_id, product_id, category) "
            "VALUES (:ds, :pid, 'toys')"
        ),
        {"ds": dataset_id, "pid": product_id},
    )


def assert_pg_error(
    conn: Connection, sql: str, error: type[psycopg.Error], params: dict | None = None
) -> DBAPIError:
    """Run `sql` and assert PostgreSQL rejects it with the given psycopg error class."""
    with pytest.raises(DBAPIError) as exc_info:
        conn.execute(text(sql), params or {})
    assert isinstance(exc_info.value.orig, error), (
        f"expected {error.__name__}, got {type(exc_info.value.orig).__name__}: "
        f"{exc_info.value.orig}"
    )
    return exc_info.value
