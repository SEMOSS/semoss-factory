#!/bin/bash
# Runs the journeys against the stand-in Monolith, with a fresh password and names of
# its own, the same way the gate does. Pass STUB_FAIL_PIXEL=CreateProject to check that
# a failing pixel fails the run. Several can run at once without clashing.
set -euo pipefail
cd "$(dirname "$0")"
E2E_PASSWORD="E2e!$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')9a"
E2E_PROJECT="selftest-$$-$RANDOM"
E2E_OUT="./out/$E2E_PROJECT"
export E2E_PASSWORD E2E_PROJECT E2E_OUT
mkdir -p "$E2E_OUT"
trap 'docker compose -f compose.selftest.yml -p "$E2E_PROJECT" down -v >/dev/null 2>&1 || true' EXIT
set +e
docker compose -f compose.selftest.yml -p "$E2E_PROJECT" up --build --abort-on-container-exit --exit-code-from journeys > "$E2E_OUT/compose.log" 2>&1
rc=$?
set -e
grep -E 'journeys-1  \|' "$E2E_OUT/compose.log" | sed 's/^[^|]*| //'
echo "$E2E_PROJECT exit $rc"
exit "$rc"
