"""Shared test fixtures.

Each test session creates a throwaway database (as qm_owner), migrates it with Alembic,
and drops it at the end, so tests never touch the real `querymind` database.
Connections to it are opened as each role, exactly as the app would.
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.api.limits import reset_login_failures
from app.config import get_settings
from app.main import app
from tests.fixtures.synthetic import (
    OTHER_EMAIL,
    OWNER_EMAIL,
    PASSWORD,
    SyntheticIds,
    build_synthetic,
)
from tests.helpers import (
    create_empty_database,
    drop_database,
    role_urls,
    run_migrations,
    url_for_database,
)

# --------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="session")
def test_database() -> Iterator[dict[str, str]]:
    """A migrated throwaway database; yields its URL for each role."""
    name = create_empty_database()
    try:
        urls = {role: url_for_database(url, name) for role, url in role_urls().items()}
        run_migrations(urls["owner"])
        yield urls
    finally:
        drop_database(name)


@pytest.fixture(scope="session")
def engines(test_database: dict[str, str]) -> Iterator[dict[str, Engine]]:
    # NullPool: every connect() is a brand-new session, so no settings leak between tests.
    created = {role: create_engine(url, poolclass=NullPool) for role, url in test_database.items()}
    yield created
    for engine in created.values():
        engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def app_engines(test_database: dict[str, str]) -> Iterator[None]:
    """Point the application's own engines (app/db.py) at the test database."""
    from app import db

    db.configure_engines(test_database["app"], test_database["analyst"])
    yield
    db.dispose_engines()


@pytest.fixture(scope="session")
def synthetic(engines: dict[str, Engine]) -> SyntheticIds:
    """Datasets A and B, committed once per session (tests must not modify them)."""
    with engines["app"].begin() as conn:
        return build_synthetic(conn)


@pytest.fixture
def client() -> TestClient:
    # Not used as a context manager: no lifespan, so no job runner or demo seed in tests.
    return TestClient(app, raise_server_exceptions=False)


def login(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture(autouse=True)
def _no_login_failures_left_over() -> None:
    reset_login_failures()


@pytest.fixture
def owner_headers(client: TestClient, synthetic: SyntheticIds) -> dict[str, str]:
    return login(client, OWNER_EMAIL, PASSWORD)


@pytest.fixture
def other_headers(client: TestClient, synthetic: SyntheticIds) -> dict[str, str]:
    return login(client, OTHER_EMAIL, PASSWORD)


@pytest.fixture(scope="session")
def probe_objects(engines: dict[str, Engine]) -> None:
    """Owner-created objects used to probe privileges: a staging table and an analytics view."""
    with engines["owner"].begin() as conn:
        conn.execute(text("CREATE TABLE staging.probe (x integer)"))
        conn.execute(text("CREATE VIEW analytics.probe_view AS SELECT 1 AS x"))


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    """An empty UPLOAD_DIR for this test."""
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


def _connection(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()


@pytest.fixture
def owner_conn(engines: dict[str, Engine]) -> Iterator[Connection]:
    yield from _connection(engines["owner"])


@pytest.fixture
def app_conn(engines: dict[str, Engine]) -> Iterator[Connection]:
    """A connection as app_rw; everything it does is rolled back after the test."""
    yield from _connection(engines["app"])


@pytest.fixture
def analyst_conn(engines: dict[str, Engine]) -> Iterator[Connection]:
    yield from _connection(engines["analyst"])


@pytest.fixture
def connect_as(engines: dict[str, Engine]) -> Iterator[Callable[[str], Connection]]:
    """Open an extra, fresh session as a given role ("owner", "app" or "analyst")."""
    opened: list[Connection] = []

    def _open(role: str) -> Connection:
        conn = engines[role].connect()
        opened.append(conn)
        return conn

    yield _open
    for conn in opened:
        conn.rollback()
        conn.close()
