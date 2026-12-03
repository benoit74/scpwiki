#!/usr/bin/env bash
# Reproduce the R0 experiment: does browsertrix's --saveState resume a crawl that
# was hard-killed? See FINDINGS.md for the recorded result.
set -euo pipefail

IMAGE="${IMAGE:-local-zimit-proc:latest}"   # crawler 1.15.4 + warc2zim
PORT="${PORT:-8099}"
WORK="${WORK:-$(mktemp -d)}"
KILL_AFTER="${KILL_AFTER:-20}"              # seconds before the hard kill
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SITE="$WORK/site"; CRAWLS="$WORK/crawls"; OUT="$WORK/out"
mkdir -p "$CRAWLS" "$OUT"; chmod 777 "$CRAWLS" "$OUT"
echo "work dir: $WORK"

cleanup() {
  [[ -n "${SERVER_PID:-}" ]] && kill "$SERVER_PID" 2>/dev/null || true
  docker rm -f r0-seg1 r0-seg2 2>/dev/null || true
}
trap cleanup EXIT

python3 "$HERE/make_site.py" --root "$SITE" --serve --port "$PORT" --delay 0.4 &
SERVER_PID=$!
sleep 2
curl -fsS -o /dev/null "http://localhost:$PORT/index.html" || { echo "server failed"; exit 1; }

CRAWL_ARGS=(
  crawl
  --seeds "http://localhost:$PORT/index.html"
  --scopeType prefix --workers 1
  --saveState always --saveStateInterval 5
  --collection r0 --generateCDX --logging stats
)

echo "--- segment 1: crawl, then SIGKILL after ${KILL_AFTER}s ---"
docker run --rm --detach --name r0-seg1 --network host -v "$CRAWLS:/crawls" \
  "$IMAGE" "${CRAWL_ARGS[@]}" >/dev/null
sleep "$KILL_AFTER"
docker kill --signal=KILL r0-seg1
sleep 2
BEFORE=$(cat "$CRAWLS"/collections/r0/pages/*.jsonl | grep -c '"url"')
echo "pages captured before kill: $BEFORE"

STATE=$(basename "$(ls -1t "$CRAWLS"/collections/r0/crawls/*.yaml | head -1)")
echo "--- segment 2: resume from $STATE ---"
# The state file holds only `state:` when the crawl was launched with CLI flags
# (crawler.js:2263 merges state into origConfig), so the original flags must be
# replayed alongside it. That is finding #1 in FINDINGS.md.
docker run --rm --name r0-seg2 --network host -v "$CRAWLS:/crawls" \
  "$IMAGE" "${CRAWL_ARGS[@]}" --config "/crawls/collections/r0/crawls/$STATE"

echo "--- building one ZIM from both segments ---"
docker run --rm -v "$CRAWLS:/crawls" -v "$OUT:/output" "$IMAGE" \
  warc2zim --output /output --name r0-test --zim-file r0-test.zim \
  --url "http://localhost:$PORT/index.html" --title "R0 test" \
  --description "R0 saveState experiment" /crawls/collections/r0/archive/

echo "--- verifying ---"
# Host zimcheck may be older than the writing libzim and then reports a bogus
# structural failure, so check with the containerised zim-tools (finding #4).
docker run --rm -v "$OUT:/data" ghcr.io/openzim/zim-tools:latest \
  zimcheck -A /data/r0-test.zim | tail -3
zimdump list "$OUT/r0-test.zim" > "$WORK/entries.txt"
python3 - "$WORK/entries.txt" <<'PY'
import re, sys
entries = open(sys.argv[1]).read().split()
want_pages = {f"page-{n:03d}.html" for n in range(1, 61)}
want_imgs = {f"img-{n:03d}.png" for n in range(1, 61)}
names = {e.rsplit("/", 1)[-1] for e in entries}
print(f"pages missing: {sorted(want_pages - names) or 'none'}")
print(f"images missing: {sorted(want_imgs - names) or 'none'}")
print(f"css: {'common.css' in names}  index: {'index.html' in names}")
PY
