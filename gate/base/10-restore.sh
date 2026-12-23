#!/bin/bash
# Runs once, when the postgres image starts on an empty data folder. Restores every
# database of this base version, then gives the starter people this copy's password.
set -euo pipefail
for f in /base/db/*.sql; do
  name=$(basename "$f" .sql)
  createdb -U "$POSTGRES_USER" "$name"
  psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$name" -f "$f" > /dev/null
  echo "restored $name"
done
if [ -n "${COPY_PASSWORD_HASH:-}" ]; then
  psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d semoss_security \
    -v salt="$COPY_PASSWORD_SALT" -v hash="$COPY_PASSWORD_HASH" <<'SQL'
UPDATE smss_user SET salt = :'salt', password = :'hash' WHERE type = 'NATIVE';
DELETE FROM password_history;
SQL
fi
# A restore that stops half way leaves a data folder that Postgres would start on next
# time without restoring. So the copy counts the database as up only when this exists.
touch /var/lib/postgresql/.base-restored
