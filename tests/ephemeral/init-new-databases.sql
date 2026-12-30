-- One database and one role for each new service, like in RDS. A candidate that starts again finds them.
SELECT format('CREATE USER %I PASSWORD ''candidate-only''', name) FROM unnest(ARRAY['map', 'organizations', 'scraper']) name
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name) \gexec
SELECT format('CREATE DATABASE %I OWNER %I', name, name) FROM unnest(ARRAY['map', 'organizations', 'scraper']) name
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = name) \gexec
\c map
CREATE EXTENSION IF NOT EXISTS postgis;
