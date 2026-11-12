#!/bin/sh
# Creates the least-privilege database roles. Mounted into /docker-entrypoint-initdb.d, so the
# official postgres entrypoint runs it once, when the data directory is first created, as the
# bootstrap superuser (POSTGRES_USER). It is idempotent: running it again (for an existing install,
# see README "Upgrading") only re-applies passwords, ownership and grants.
#
#   APP_DB_USER      owns the database and its schema; the api connects as this role and runs the
#                    migrations with it. NOT a superuser, cannot create roles or databases.
#   BACKUP_DB_USER   read-only (pg_read_all_data): all the backup service needs for pg_dump.
#
# The superuser (POSTGRES_USER) is used only to run this script and for manual administration.
# Passwords come from the environment and are passed to psql as variables (never spliced into
# shell or SQL text), so any character is safe.
set -eu

: "${POSTGRES_USER:?}" "${POSTGRES_DB:?}"
: "${APP_DB_USER:?APP_DB_USER is not set}" "${APP_DB_PASSWORD:?APP_DB_PASSWORD is not set}"
: "${BACKUP_DB_USER:?BACKUP_DB_USER is not set}" "${BACKUP_DB_PASSWORD:?BACKUP_DB_PASSWORD is not set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v app_user="$APP_DB_USER" -v app_pw="$APP_DB_PASSWORD" \
    -v backup_user="$BACKUP_DB_USER" -v backup_pw="$BACKUP_DB_PASSWORD" \
    -v dbname="$POSTGRES_DB" <<'SQL'
-- Roles: create when missing, then (re)set the attributes and the password.
SELECT format('CREATE ROLE %I LOGIN', :'app_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user') \gexec
SELECT format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
              :'app_user', :'app_pw') \gexec

SELECT format('CREATE ROLE %I LOGIN', :'backup_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'backup_user') \gexec
SELECT format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
              :'backup_user', :'backup_pw') \gexec
SELECT format('GRANT pg_read_all_data TO %I', :'backup_user') \gexec

-- Only these roles (and the superuser) may connect.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'dbname') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I, %I', :'dbname', :'app_user', :'backup_user') \gexec

-- The application role owns the database, the schema and everything in it (a fresh install has
-- nothing in it yet; an existing one is handed over table by table).
SELECT format('ALTER DATABASE %I OWNER TO %I', :'dbname', :'app_user') \gexec
SELECT format('ALTER SCHEMA public OWNER TO %I', :'app_user') \gexec
SELECT format('ALTER TABLE %I.%I OWNER TO %I', schemaname, tablename, :'app_user')
FROM pg_tables WHERE schemaname = 'public' \gexec
SELECT format('ALTER SEQUENCE %I.%I OWNER TO %I', sequence_schema, sequence_name, :'app_user')
FROM information_schema.sequences WHERE sequence_schema = 'public' \gexec
SELECT format('ALTER VIEW %I.%I OWNER TO %I', schemaname, viewname, :'app_user')
FROM pg_views WHERE schemaname = 'public' \gexec
SQL
