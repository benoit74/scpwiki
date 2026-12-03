#!/usr/bin/env bash
# Validate zimlint in both directions: a complete ZIM must be clean, and a ZIM
# with known-missing pages must yield exactly those. See FINDINGS.md.
set -euo pipefail

IMAGE="${IMAGE:-local-zimit-proc:latest}"
PORT="${PORT:-8099}"
WORK="${WORK:-$(mktemp -d)}"
LIMIT="${LIMIT:-21}"               # index + 20 of 60 pages
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"

SITE="$WORK/site"
mkdir -p "$WORK"/{full,trunc,fullout,truncout}
chmod 777 "$WORK"/{full,trunc,fullout,truncout}
echo "work dir: $WORK"

cleanup() { [[ -n "${SERVER_PID:-}" ]] && kill "$SERVER_PID" 2>/dev/null || true; }
trap cleanup EXIT

python3 "$ROOT/experiments/r0-savestate/make_site.py" \
  --root "$SITE" --serve --port "$PORT" --delay 0.05 &
SERVER_PID=$!
sleep 2

crawl_and_build() {  # $1=name $2=pageLimit(0=all)
  local name=$1 limit=$2 extra=()
  [[ "$limit" != 0 ]] && extra=(--pageLimit "$limit")
  docker run --rm --network host -v "$WORK/$name:/crawls" "$IMAGE" crawl \
    --seeds "http://localhost:$PORT/index.html" --scopeType prefix --workers 2 \
    --collection "$name" --logging stats "${extra[@]}" >/dev/null
  docker run --rm -v "$WORK/$name:/crawls" -v "$WORK/${name}out:/output" "$IMAGE" \
    warc2zim --output /output --name "$name" --zim-file "$name.zim" \
    --url "http://localhost:$PORT/index.html" --title "$name" \
    --description "zimlint validation" "/crawls/collections/$name/archive/" >/dev/null
}

echo "--- building complete and truncated ZIMs ---"
crawl_and_build full 0
crawl_and_build trunc "$LIMIT"

run_lint() {
  uv run --quiet --with libzim python "$ROOT/src/scpwiki/zimlint.py" \
    "$1" --in-scope localhost --json "$2"
}

echo "--- complete ZIM: expect no findings ---"
run_lint "$WORK/fullout/full.zim" "$WORK/full.json" | head -4

echo "--- truncated ZIM: expect exactly the uncaptured pages ---"
run_lint "$WORK/truncout/trunc.zim" "$WORK/trunc.json" | head -4 || true

uv run --quiet --with libzim python - "$WORK" <<'PY'
import json, re, sys
from libzim.reader import Archive
work = sys.argv[1]
present = {
    int(m.group(1))
    for i in range(Archive(f"{work}/truncout/trunc.zim").all_entry_count)
    if (m := re.search(r"page-(\d{3})\.html$",
                       Archive(f"{work}/truncout/trunc.zim").get_entry_by_id(i).path))
}
report = json.load(open(f"{work}/trunc.json"))
flagged = {
    int(m.group(1))
    for group in (report["escaped_absent"], report["escaped_present"],
                  report["escaped_alias"], report["dangling"])
    for examples in group.values()
    for e in examples
    if (m := re.search(r"page-(\d{3})\.html", e.split("->")[-1]))
}
expected = set(range(1, 61)) - present
full = json.load(open(f"{work}/full.json"))
clean = not (full["escaped_absent"] or full["escaped_present"]
             or full["escaped_alias"] or full["dangling"])
print(f"complete ZIM clean:  {clean}")
print(f"false negatives:     {sorted(expected - flagged) or 'none'}")
print(f"false positives:     {sorted(flagged & present) or 'none'}")
ok = clean and flagged == expected
print(f"VALIDATION {'PASS' if ok else 'FAIL'}")
sys.exit(0 if ok else 1)
PY
