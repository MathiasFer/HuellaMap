#!/bin/sh
# Local-only bootstrap of the n8n PostgreSQL container. The official postgres image runs this file
# once, on an empty data volume. Passwords come from the container environment and are read with
# psql \getenv, so they never appear in a process argument list or in this repository.
set -eu

: "${N8N_DB_PASSWORD:?N8N_DB_PASSWORD must be set}"
: "${N8N_AUTOMATION_DB_PASSWORD:?N8N_AUTOMATION_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv n8n_password N8N_DB_PASSWORD
CREATE ROLE n8n LOGIN PASSWORD :'n8n_password';
ALTER DATABASE n8n OWNER TO n8n;
ALTER SCHEMA public OWNER TO n8n;
REVOKE ALL ON DATABASE n8n FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE n8n TO n8n;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /automation-db/automation-schema.sql

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv automation_password N8N_AUTOMATION_DB_PASSWORD
ALTER ROLE automation_workflow LOGIN PASSWORD :'automation_password' CONNECTION LIMIT 20;
GRANT CONNECT ON DATABASE n8n TO automation_workflow;
SQL
