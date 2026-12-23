#!/bin/bash
# Checks image.py with a small stand-in image and a registry on this machine: the image that
# is stored is the one that was saved, and a changed or swapped file is refused.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
name="image-selftest-$$"
image="semoss-e2e:run-1-1"
export SEMOSS_REPO=SEMOSS/Semoss SEMOSS_REF=refs/pull/1/head MONOLITH_REPO=SEMOSS/Monolith MONOLITH_REF=dev UI_REPO=SEMOSS/semoss-ui UI_REF=dev
SEMOSS_SHA=$(printf '1%.0s' {1..40}) MONOLITH_SHA=$(printf '2%.0s' {1..40}) UI_SHA=$(printf '3%.0s' {1..40})
export SEMOSS_SHA MONOLITH_SHA UI_SHA
trap 'docker rm -f "$name" > /dev/null 2>&1 || true; docker image rm -f "$image" semoss-e2e:other > /dev/null 2>&1 || true; rm -rf "$work"' EXIT
ok() { echo "PASS $1"; }
refused() { local what=$1; shift; if "$@" > "$work/log" 2>&1; then echo "FAIL $what was not refused"; exit 1; fi; ok "$what is refused"; }

docker run -d --name "$name" -p 127.0.0.1::5000 registry:3 > /dev/null
port=$(docker port "$name" 5000 | head -1 | sed 's/.*://')
target="localhost:$port/semoss/semoss-factory/semoss"
until curl -fs "http://localhost:$port/v2/" > /dev/null; do sleep 1; done

printf 'FROM scratch\nCOPY a /a\n' > "$work/Dockerfile"
echo one > "$work/a" && docker build -q --provenance=false -t "$image" "$work" > /dev/null
sha=$(python3 image.py save "$image" "$work/image.tar.zst")
docker image rm -f "$image" > /dev/null
config=$(python3 image.py load "$work/image.tar.zst" "$sha" "$image")
ok "the image is saved and loaded"

part=$(python3 image.py store "$work/image.tar.zst" "$sha" "$image" "$target" run-1-1 "$(python3 image.py code-tag)")
digest=$(jq -r .digest <<< "$part")
[ "$(jq -r .configDigest <<< "$part")" = "$config" ]
[ "$(python3 image.py pin "$target:run-1-1")" = "$target@$digest" ]
[ "$(python3 image.py pin "$target:semoss-111111111111_monolith-222222222222_ui-333333333333")" = "$target@$digest" ]
ok "both tags point at the stored digest, and the config is the saved image's"

IMAGE_JSON=$part VERSION=6.1.0-SNAPSHOT BUILT_FROM="quay.io/x@$digest" GITHUB_RUN_ID=1 GITHUB_RUN_ATTEMPT=1 GITHUB_SERVER_URL=https://github.com \
  GITHUB_REPOSITORY=SEMOSS/semoss-factory GITHUB_SHA=$SEMOSS_SHA python3 image.py record image "$work/image-record.json"
jq -e --arg d "$digest" '.schema == "semoss-factory/image-record/v1" and .image.digest == $d and .sources.semoss.ref == "refs/pull/1/head" and .run.attempt == 1' "$work/image-record.json" > /dev/null
if [ -n "${KEEP_RECORD:-}" ]; then cp "$work/image-record.json" "$KEEP_RECORD"; fi
ok "the record is written"

echo two > "$work/a" && docker build -q --provenance=false -t semoss-e2e:other "$work" > /dev/null
other=$(python3 image.py save semoss-e2e:other "$work/other.tar.zst")
refused "a file with another checksum" python3 image.py store "$work/other.tar.zst" "$sha" "$image" "$target" run-1-2
refused "a file that holds another image" python3 image.py store "$work/other.tar.zst" "$other" "$image" "$target" run-1-2
docker save "$image" semoss-e2e:other | zstd -q -c > "$work/both.tar.zst"
refused "a file that holds two images" python3 image.py load "$work/both.tar.zst" "$(sha256sum "$work/both.tar.zst" | cut -d' ' -f1)" "$image"
refused "a made-up version" env IMAGE_JSON="$part" VERSION='1; rm' BUILT_FROM=x GITHUB_RUN_ID=1 python3 image.py record image "$work/x.json"
refused "a ref with a space" python3 image.py resolve SEMOSS/Semoss 'dev --upload-pack=x'

python3 - <<'PY'
import datetime, image
now = datetime.datetime(2026, 12, 22, tzinfo=datetime.timezone.utc)
v = lambda i, day, tags: {"id": i, "created_at": f"2026-12-{day:02}T00:00:00Z", "metadata": {"container": {"tags": tags}}}
got = image.expired([v(1, 1, ["run-1-1", "semoss-111111111111_monolith-2_ui-3"]), v(2, 20, ["run-2-1"]), v(3, 1, ["v1"]), v(4, 1, ["run-3-1", "keep"]), v(5, 1, [])], 14, now)
assert [i for i, _ in got] == [1], got
PY
ok "cleanup picks only old images that nothing but a run names"
