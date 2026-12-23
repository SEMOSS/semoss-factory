#!/bin/bash
# Checks pack.py and the base image without SEMOSS: a small container stands in for it, and
# Postgres holds a cut-down security database. The base must bring back the rows and the
# files, set a new password, and hold no old one. A restore that fails must never look done.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
n="base-selftest-$$"
export SEMOSS_REPO=SEMOSS/Semoss SEMOSS_REF=dev MONOLITH_REPO=SEMOSS/Monolith MONOLITH_REF=dev UI_REPO=SEMOSS/semoss-ui UI_REF=dev
SEMOSS_SHA=$(printf '1%.0s' {1..40}) MONOLITH_SHA=$(printf '2%.0s' {1..40}) UI_SHA=$(printf '3%.0s' {1..40})
E2E_PASSWORD="Old!$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
export SEMOSS_SHA MONOLITH_SHA UI_SHA E2E_PASSWORD
trap 'docker rm -fv "$n-app" "$n-db" "$n-new" "$n-bad" > /dev/null 2>&1 || true; docker image rm -f "$n" "$n:bad" > /dev/null 2>&1 || true; rm -rf "$work"' EXIT
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; exit 1; }
wait_for() { for _ in $(seq 1 60); do if "$@" > /dev/null 2>&1; then return 0; fi; sleep 1; done; bad "waited too long for: $*"; }
sql() { docker exec "$1" psql -h 127.0.0.1 -U myuser -d "$2" -Atqc "$3"; }

docker run -d --name "$n-db" -e POSTGRES_USER=myuser -e POSTGRES_PASSWORD=mypassword -e POSTGRES_DB=myuser \
  -v "$PWD/../init.sql:/docker-entrypoint-initdb.d/init.sql:ro" postgres:18 > /dev/null
docker run -d --init --name "$n-app" python:3.13-slim sh -c \
  'mkdir -p /opt/semosshome/cache && exec sleep 1000' > /dev/null
docker exec "$n-app" sh -c 'mkdir -p /opt/semosshome/project/factory-project-base__p1/app /opt/semosshome/model /opt/semosshome/logs
  echo hello > /opt/semosshome/project/factory-project-base__p1/app/index.html; echo x=1 > /opt/semosshome/model/factory-model-base__m1.smss; echo noise > /opt/semosshome/logs/server.log'
wait_for docker exec "$n-db" pg_isready -h 127.0.0.1 -U myuser
sql "$n-db" semoss_security "CREATE TABLE smss_user (id text, type text, password text, salt text); CREATE TABLE password_history (userid text, password text);
  INSERT INTO smss_user VALUES ('e2e-owner','NATIVE','$E2E_PASSWORD','salt'); INSERT INTO password_history VALUES ('e2e-owner','$E2E_PASSWORD')"
echo '{"project": {"id": "p1", "name": "factory-project-base"}}' > "$work/ids.json"

# docker diff lists project/ itself as added here, because the stand-in ships no such folder.
python3 pack.py pack "$n-app" "$n-db" "$work/ids.json" v7 "$work/base"
[ "$(tar -tzf "$work/base/files.tar.gz" | sort | tr '\n' ' ')" = "model/factory-model-base__m1.smss project/factory-project-base__p1/ project/factory-project-base__p1/app/ project/factory-project-base__p1/app/index.html " ] || bad "the files: $(tar -tzf "$work/base/files.tar.gz")"
ok "only what the seed added is packed"
if grep -rqF "$E2E_PASSWORD" "$work/base"; then bad "the old password is in the base"; fi
[ "$(jq -r '.version, (.databases | length), .postgresMajor' "$work/base/manifest.json" | xargs)" = "v7 8 18" ] || bad "the manifest"
if [ -n "${KEEP_MANIFEST:-}" ]; then cp "$work/base/manifest.json" "$KEEP_MANIFEST"; fi
ok "all 8 databases are packed, with no old password"

docker build -q --provenance=false --build-arg VERSION=v7 -t "$n" "$work/base" > /dev/null
python3 pack.py password 'New!pass-1' > "$work/password.env"
docker run -d --name "$n-new" --env-file "$work/password.env" -e POSTGRES_USER=myuser -e POSTGRES_PASSWORD=other -e POSTGRES_DB=myuser "$n" > /dev/null
wait_for docker exec "$n-new" sh -c 'test -f /var/lib/postgresql/.base-restored && pg_isready -h 127.0.0.1 -U myuser'
IFS='|' read -r salt hash <<< "$(sql "$n-new" semoss_security "SELECT salt, password FROM smss_user WHERE id = 'e2e-owner'")"
python3 - "$salt" "$hash" <<'PY' || bad "the new password doesn't fit the stored hash"
import base64, hashlib, sys
name, rounds, salt = sys.argv[1].split("$")
got = hashlib.pbkdf2_hmac("sha256", b"New!pass-1", base64.b64decode(salt), int(rounds), 32)
sys.exit(0 if name == "pbkdf2-sha256" and base64.b64encode(got).decode() == sys.argv[2] else 1)
PY
[ "$(sql "$n-new" semoss_security 'SELECT count(*) FROM password_history')" = 0 ] || bad "the password history"
ok "a new database starts from the base, with a password of its own"

echo 'SELECT * FROM not_there;' >> "$work/base/db/semoss_themes.sql"
docker build -q --provenance=false --build-arg VERSION=v7 -t "$n:bad" "$work/base" > /dev/null
docker run -d --name "$n-bad" --env-file "$work/password.env" -e POSTGRES_USER=myuser -e POSTGRES_PASSWORD=other -e POSTGRES_DB=myuser "$n:bad" > /dev/null
wait_for sh -c "[ \"\$(docker inspect -f '{{.State.Running}}' $n-bad)\" = false ]"
docker start "$n-bad" > /dev/null
wait_for docker exec "$n-bad" pg_isready -h 127.0.0.1 -U myuser
if docker exec "$n-bad" test -f /var/lib/postgresql/.base-restored; then bad "a failed restore looks done"; fi
ok "a restore that failed never looks done, even after a restart"
