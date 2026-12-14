#!/bin/bash
# One-time cluster setup, run as the postgres superuser.
#  - Docker: runs automatically from /docker-entrypoint-initdb.d on the first start only.
#  - CI: run by hand with PGHOST/PGUSER/PGPASSWORD pointing at the service container.
#
# Only things a non-superuser cannot do live here: creating roles, role defaults,
# the set_config privilege, and creating the database. Everything else
# (schemas, tables, grants, RLS) is an Alembic migration run as qm_owner.
set -e

: "${QM_OWNER_PASSWORD:?QM_OWNER_PASSWORD is required}"
: "${APP_RW_PASSWORD:?APP_RW_PASSWORD is required}"
: "${ANALYST_RO_PASSWORD:?ANALYST_RO_PASSWORD is required}"
QM_DB_NAME="${QM_DB_NAME:-querymind}"
PG_SUPERUSER="${POSTGRES_USER:-${PGUSER:-postgres}}"

# 1. Roles. No role is a member of another, none is superuser or bypasses RLS.
#    qm_owner gets CREATEDB only so the test suite can create throwaway databases.
psql -v ON_ERROR_STOP=1 --username "$PG_SUPERUSER" --dbname postgres \
  -v owner_pw="$QM_OWNER_PASSWORD" \
  -v app_pw="$APP_RW_PASSWORD" \
  -v ro_pw="$ANALYST_RO_PASSWORD" <<'SQL'
CREATE ROLE qm_owner   LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE CREATEDB   NOREPLICATION NOINHERIT PASSWORD :'owner_pw';
CREATE ROLE app_rw     LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION NOINHERIT PASSWORD :'app_pw';
CREATE ROLE analyst_ro LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION NOINHERIT PASSWORD :'ro_pw';

-- Role defaults for the analytical role (spec 5.1).
ALTER ROLE analyst_ro SET default_transaction_read_only = on;
ALTER ROLE analyst_ro SET statement_timeout = '5s';
ALTER ROLE analyst_ro SET idle_in_transaction_session_timeout = '10s';
SQL

# 2. set_config is owned by the superuser, so only the superuser can change who may run it.
#    Apply it to template1 first: every database created afterwards (the app database
#    and the throwaway test databases) inherits the restriction.
psql -v ON_ERROR_STOP=1 --username "$PG_SUPERUSER" --dbname template1 <<'SQL'
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
GRANT  EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO qm_owner, app_rw;
SQL

# 3. The application database, owned by qm_owner.
psql -v ON_ERROR_STOP=1 --username "$PG_SUPERUSER" --dbname postgres \
  -v dbname="$QM_DB_NAME" <<'SQL'
CREATE DATABASE :"dbname" OWNER qm_owner;
SQL

echo "querymind init: roles and database '$QM_DB_NAME' created"
