#!/bin/sh
# Creates the database roles required by ADR-0004. Runs once, on an empty data
# directory, via the postgres image's /docker-entrypoint-initdb.d hook. The same
# directory is mounted by the Testcontainers fixture in apps/api/tests.
#
# - benchpress_owner: owns the database and schema, runs migrations.
# - benchpress_app:   used by the application and tests; DML only, never
#                     superuser or BYPASSRLS, so row-level security applies.
# - benchpress_worker: the background worker (ADR-0003); no default privileges, every
#                     right is granted explicitly by the migration that creates a table.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v owner_password="${BENCHPRESS_OWNER_PASSWORD:-benchpress_owner}" \
  -v app_password="${BENCHPRESS_APP_PASSWORD:-benchpress_app}"   -v worker_password="${BENCHPRESS_WORKER_PASSWORD:-benchpress_worker}" <<'EOSQL'
CREATE ROLE benchpress_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE benchpress_app LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE benchpress_worker LOGIN PASSWORD :'worker_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

-- Owning the database makes benchpress_owner the pg_database_owner, which owns
-- the public schema since Postgres 15.
ALTER DATABASE :"DBNAME" OWNER TO benchpress_owner;
GRANT CONNECT ON DATABASE :"DBNAME" TO benchpress_app, benchpress_worker;
GRANT USAGE ON SCHEMA public TO benchpress_app, benchpress_worker;

-- Tables and sequences created by migrations are usable by the app role.
ALTER DEFAULT PRIVILEGES FOR ROLE benchpress_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO benchpress_app;
ALTER DEFAULT PRIVILEGES FOR ROLE benchpress_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO benchpress_app;
EOSQL
