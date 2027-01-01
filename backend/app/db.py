"""Database engines and the dataset-context helper.

- app engine (app_rw): API, ingestion runner, audit writes. RLS applies to it.
- analyst engine (analyst_ro): used only by the sqlguard executor.

The owner URL is deliberately not used here; only Alembic connects as qm_owner.
Engines are created lazily so tests can point them at a throwaway database.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, text

from app.config import get_settings

_ENGINE_OPTIONS = {
    "pool_pre_ping": True,
    "connect_args": {"connect_timeout": 5},
}

_engines: dict[str, Engine] = {}


def configure_engines(app_url: str, analyst_url: str, **options) -> None:
    """Replace both engines (used by tests to target their own database)."""
    dispose_engines()
    _engines["app"] = create_engine(app_url, **{**_ENGINE_OPTIONS, **options})
    _engines["analyst"] = create_engine(analyst_url, **{**_ENGINE_OPTIONS, **options})


def dispose_engines() -> None:
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()


def app_engine() -> Engine:
    if "app" not in _engines:
        _engines["app"] = create_engine(get_settings().database_url_app, **_ENGINE_OPTIONS)
    return _engines["app"]


def analyst_engine() -> Engine:
    if "analyst" not in _engines:
        _engines["analyst"] = create_engine(get_settings().database_url_analyst, **_ENGINE_OPTIONS)
    return _engines["analyst"]


def checked_dataset_id(dataset_id: object) -> int:
    """Return the value only if it is a positive int (bool excluded); it becomes a literal."""
    if type(dataset_id) is not int or dataset_id <= 0:
        raise ValueError(f"dataset_id must be a positive int, got {dataset_id!r}")
    return dataset_id


def bind_dataset(conn: Connection, dataset_id: int) -> None:
    """SET LOCAL app.dataset_id inside the current transaction (fails closed after it ends)."""
    conn.execute(text(f"SET LOCAL app.dataset_id = {checked_dataset_id(dataset_id)}"))


def fetch_all(conn: Connection, sql: str, params: dict | None = None) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def fetch_one(conn: Connection, sql: str, params: dict | None = None) -> dict[str, Any] | None:
    row = conn.execute(text(sql), params or {}).mappings().one_or_none()
    return None if row is None else dict(row)


def fetch_page(
    conn: Connection, columns: str, source: str, order_by: str, params: dict[str, Any]
) -> dict[str, Any]:
    """One page of `source` (a table with its conditions); params hold :limit and :offset."""
    return {
        "items": fetch_all(
            conn,
            f"SELECT {columns} FROM {source} ORDER BY {order_by} LIMIT :limit OFFSET :offset",
            params,
        ),
        "total": conn.execute(text(f"SELECT count(*) FROM {source}"), params).scalar_one(),
        "limit": params["limit"],
        "offset": params["offset"],
    }


@contextmanager
def dataset_transaction(
    engine: Engine, dataset_id: int, *, read_only: bool = False
) -> Iterator[Connection]:
    """Open a transaction with app.dataset_id bound; commit on success, roll back on error.

    The analyst engine may only be used read-only.
    """
    dataset_id = checked_dataset_id(dataset_id)
    if engine is _engines.get("analyst") and not read_only:
        raise ValueError("the analyst engine may only be used with read_only=True")
    with engine.connect() as conn, conn.begin():
        if read_only:
            conn.execute(text("SET TRANSACTION READ ONLY"))
        bind_dataset(conn, dataset_id)
        yield conn
