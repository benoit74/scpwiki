#!/usr/bin/env bash
# Reproduce the Phase 1 run: 10 real SCP pages, one per failure mode.
# See FINDINGS.md for the recorded result.
set -euo pipefail

IMAGE="${IMAGE:-local-zimit-proc:latest}"
WORK="${WORK:-$(mktemp -d)}"
PORT="${PORT:-8181}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"

mkdir -p "$WORK"/{crawls,out}; chmod 777 "$WORK"/{crawls,out}
echo "work dir: $WORK"

python3 -c "
import sys; sys.path.insert(0,'$ROOT/src')
from scpwiki.profile import PHASE1_SLUGS
print('\n'.join(PHASE1_SLUGS))" > "$WORK/slugs.txt"

PYTHONPATH="$ROOT/src" uv run --quiet --with pyyaml python "$ROOT/src/scpwiki/crawlconfig.py" \
  --profile en --slugs-file "$WORK/slugs.txt" --collection phase1 \
  --output "$WORK/crawls/phase1.yaml" --workers 2

# workers is deliberately low: Wikidot 503s and times out under load, and #402's
# history suggests earlier attempts' failure storms were partly self-inflicted.
docker run --rm -v "$WORK/crawls:/crawls" --shm-size 2g "$IMAGE" \
  crawl --config /crawls/phase1.yaml

docker run --rm -v "$WORK/crawls:/crawls" -v "$WORK/out:/output" "$IMAGE" \
  warc2zim --output /output --name scp-phase1 --zim-file scp-phase1.zim \
  --url https://scp-wiki.wikidot.com/scp-173 \
  --title "SCP Foundation (phase 1)" --description "Phase 1: 10-page mechanism test" \
  --lang eng /crawls/collections/phase1/archive/

echo "--- zimlint ---"
uv run --quiet --with libzim python "$ROOT/src/scpwiki/zimlint.py" \
  "$WORK/out/scp-phase1.zim" \
  --in-scope scp-wiki.wikidot.com --in-scope scpwiki.com --in-scope scp-wiki.net \
  --in-scope scp-wiki.wdfiles.com --canonical scp-wiki.wikidot.com \
  --check-chains --json "$WORK/lint.json" || true

echo "--- zimcheck (containerised: the host binary may be older than the writing libzim) ---"
docker run --rm -v "$WORK/out:/data" ghcr.io/openzim/zim-tools:latest \
  zimcheck -A /data/scp-phase1.zim | tail -5 || true

echo "--- bytes by host ---"
uv run --quiet --with libzim python - "$WORK/out/scp-phase1.zim" <<'PY'
import collections, sys
from libzim.reader import Archive
a = Archive(sys.argv[1]); b = collections.Counter(); n = collections.Counter()
for i in range(a.all_entry_count):
    e = a.get_entry_by_id(i)
    host = (e.path[2:] if e.path.startswith("-/") else e.path).split("/")[0]
    n[host] += 1
    if not e.is_redirect: b[host] += e.get_item().size
total = sum(b.values())
AD = ("scalibur","confiant","geoedge","nitropay","nitrocnct","doubleclick","inmobi")
ads = sum(v for k, v in b.items() if any(a in k for a in AD))
for host, size in b.most_common(10):
    print(f"  {host:46} {n[host]:5} {size:12,} {size/total:5.1%}")
print(f"  ad/tracking share: {ads:,} / {total:,} = {ads/total:.1%}")
PY

echo "serve with: kiwix-serve --port $PORT $WORK/out/scp-phase1.zim"
