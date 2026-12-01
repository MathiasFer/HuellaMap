#!/usr/bin/env bash
set -eo pipefail

# This script is executed by the PostgreSQL entrypoint on first database initialization
# (/docker-entrypoint-initdb.d/). It creates dedicated roles and databases for
# Keycloak (Identity Service) and Reports Service, enabling PostGIS in the reports database.

echo "[init-databases] Starting PostgreSQL idempotent initialization..."

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- Keycloak database and user
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${KEYCLOAK_DB_USER:-keycloak}') THEN
            CREATE ROLE ${KEYCLOAK_DB_USER:-keycloak} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT ENCRYPTED PASSWORD '$KEYCLOAK_DB_PASSWORD';
            RAISE NOTICE 'Role % created', '${KEYCLOAK_DB_USER:-keycloak}';
        ELSE
            ALTER ROLE ${KEYCLOAK_DB_USER:-keycloak} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT ENCRYPTED PASSWORD '$KEYCLOAK_DB_PASSWORD';
            RAISE NOTICE 'Role % already exists, updated password', '${KEYCLOAK_DB_USER:-keycloak}';
        END IF;
    END
    \$\$;

    SELECT 'CREATE DATABASE ${KEYCLOAK_DB_NAME:-keycloak} OWNER ${KEYCLOAK_DB_USER:-keycloak}'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${KEYCLOAK_DB_NAME:-keycloak}')\gexec

    REVOKE ALL ON DATABASE ${KEYCLOAK_DB_NAME:-keycloak} FROM PUBLIC;
    GRANT CONNECT, TEMPORARY ON DATABASE ${KEYCLOAK_DB_NAME:-keycloak} TO ${KEYCLOAK_DB_USER:-keycloak};

    -- Reports database and user
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${REPORTS_DB_USER:-reports}') THEN
            CREATE ROLE ${REPORTS_DB_USER:-reports} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT ENCRYPTED PASSWORD '$REPORTS_DB_PASSWORD';
            RAISE NOTICE 'Role % created', '${REPORTS_DB_USER:-reports}';
        ELSE
            ALTER ROLE ${REPORTS_DB_USER:-reports} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT ENCRYPTED PASSWORD '$REPORTS_DB_PASSWORD';
            RAISE NOTICE 'Role % already exists, updated password', '${REPORTS_DB_USER:-reports}';
        END IF;
    END
    \$\$;

    SELECT 'CREATE DATABASE ${REPORTS_DB_NAME:-reports} OWNER ${REPORTS_DB_USER:-reports}'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${REPORTS_DB_NAME:-reports}')\gexec

    REVOKE ALL ON DATABASE ${REPORTS_DB_NAME:-reports} FROM PUBLIC;
    GRANT CONNECT, TEMPORARY ON DATABASE ${REPORTS_DB_NAME:-reports} TO ${REPORTS_DB_USER:-reports};
EOSQL

# Enable PostGIS extension and grant schema privileges in reports database
echo "[init-databases] Enabling PostGIS in database ${REPORTS_DB_NAME:-reports}..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "${REPORTS_DB_NAME:-reports}" <<-EOSQL
    CREATE EXTENSION IF NOT EXISTS postgis;
    GRANT ALL ON SCHEMA public TO ${REPORTS_DB_USER:-reports};
    ALTER SCHEMA public OWNER TO ${REPORTS_DB_USER:-reports};
EOSQL

echo "[init-databases] Database initialization completed successfully."
touch /var/lib/postgresql/data/.huellamap-init-complete
