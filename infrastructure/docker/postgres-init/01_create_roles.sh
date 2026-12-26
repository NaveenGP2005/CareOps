#!/bin/sh
set -eu

: "${POSTGRES_USER:?POSTGRES_USER must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"
: "${POSTGRES_RO_PASSWORD:?POSTGRES_RO_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v ro_pass="$POSTGRES_RO_PASSWORD" <<'EOSQL'
SELECT set_config('careops.ro_pass', :'ro_pass', false);
DO $$
DECLARE
    ro_pw TEXT := current_setting('careops.ro_pass', true);
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'careops_ai_ro') THEN
        EXECUTE format(
            'CREATE ROLE careops_ai_ro LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE',
            ro_pw
        );
    END IF;
END;
$$;
EOSQL

