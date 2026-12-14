"""Alembic environment. Migrations run as qm_owner, never as a superuser."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _database_url() -> str:
    # Tests pass the URL of their throwaway database here.
    url = config.attributes.get("url")
    if url:
        return url
    from app.config import get_settings

    owner_url = get_settings().database_url_owner
    if not owner_url:
        raise RuntimeError("DATABASE_URL_OWNER is not set; migrations must run as qm_owner")
    return owner_url


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            # A superuser would own the analytics views, and owner-rights views owned by a
            # superuser bypass RLS. Refuse instead of silently creating an unsafe schema.
            is_superuser = connection.execute(
                text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            ).scalar_one()
            if is_superuser:
                raise RuntimeError("refusing to run migrations as a superuser; use qm_owner")
            connection.commit()

            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline mode is not supported")

run_migrations_online()
