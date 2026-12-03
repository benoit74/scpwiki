"""Split a seed list into content-defined chunks.

A chunk is the project's unit of crawling *and* its durable artifact: completed
chunks are uploaded to S3 so a dead scraper resumes from the bucket instead of
re-crawling days of work (docs/design.md §2.5).

That durability is only worth anything if chunk boundaries are **content-defined**
rather than positional. With positional boundaries ("pages 601-700 of the
enumeration"), inserting one new SCP shifts the membership of every later chunk and
invalidates the whole cache on the next enumeration — the bucket would be useless
from the second run onward. So boundaries are placed where a hash of the URL falls
below a threshold, as rsync and restic do it, which confines the effect of an
insertion to the single chunk the new page sorts into.

Two keys come out of this, and they do different jobs:

* ``chunk_id``   - hash of the member URLs. Stable identity; the S3 key.
* ``content_key`` - hash of (url, revision_count) pairs. Cache validity: a chunk may
  be served from the bucket only while both its membership and its pages' revisions
  are unchanged.
"""

import argparse
import hashlib
import json
import statistics
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Average chunk size, in pages. The boundary test fires with probability 1/TARGET
# per page, so chunks average TARGET pages with a geometric spread; MIN and MAX
# clamp the tails so no chunk is pathologically small or large.
DEFAULT_TARGET = 100
MIN_FACTOR = 0.25
MAX_FACTOR = 3.0


def _digest(value: str) -> int:
    """Stable 64-bit digest of `value`.

    `hash()` is deliberately not used: Python salts string hashing per process, so
    boundaries would move between runs and every chunk would miss the cache.
    """
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    content_key: str
    urls: tuple[str, ...]

    @property
    def size(self) -> int:
        return len(self.urls)


def _key(urls: list[str], revisions: dict[str, int | None] | None = None) -> str:
    """Hash a chunk's membership, optionally including each page's revision."""
    hasher = hashlib.sha256()
    for url in urls:
        hasher.update(url.encode())
        if revisions is not None:
            hasher.update(f"@{revisions.get(url)}".encode())
        hasher.update(b"\n")
    return hasher.hexdigest()[:16]


def chunk_seeds(rows: list[dict[str, Any]], target: int = DEFAULT_TARGET) -> list[Chunk]:
    """Split `rows` into content-defined chunks of ~`target` pages each."""
    if target < 1:
        raise ValueError("target must be >= 1")
    revisions = {row["url"]: row.get("revision_count") for row in rows}
    # Canonical order first: boundaries must not depend on enumeration order.
    urls = sorted(revisions)
    minimum = max(1, int(target * MIN_FACTOR))
    maximum = max(minimum + 1, int(target * MAX_FACTOR))
    # The `minimum` guard suppresses boundaries in the first `minimum` pages of
    # every chunk, so the random part only runs over the remainder. Sizing the
    # threshold off `target` directly would therefore yield chunks averaging
    # `minimum + target`; it has to be sized off the remainder to average `target`.
    threshold = (1 << 64) // max(1, target - minimum)

    chunks: list[Chunk] = []
    current: list[str] = []
    for url in urls:
        current.append(url)
        at_boundary = _digest(url) < threshold and len(current) >= minimum
        if at_boundary or len(current) >= maximum:
            chunks.append(
                Chunk(_key(current), _key(current, revisions), tuple(current))
            )
            current = []
    if current:
        chunks.append(Chunk(_key(current), _key(current, revisions), tuple(current)))
    return chunks


def load_seeds(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text().splitlines()
        if line.strip()
    ]


def _report(chunks: list[Chunk]) -> None:
    sizes = [c.size for c in chunks]
    print(f"chunks: {len(chunks)}  pages: {sum(sizes)}")
    print(
        f"size min={min(sizes)} median={statistics.median(sizes):.0f} "
        f"mean={statistics.mean(sizes):.1f} max={max(sizes)}"
    )


def stability_check(rows: list[dict[str, Any]], target: int) -> int:
    """Insert a synthetic page, re-chunk, and report how many chunks moved.

    This is the Phase 0 exit criterion for §2.5: a single insertion must perturb
    exactly one chunk. Returns the number of chunks whose membership changed.
    """
    before = chunk_seeds(rows, target)
    synthetic = {
        "url": "http://scp-wiki.wikidot.com/scp-0000-synthetic-probe",
        "revision_count": 1,
    }
    after = chunk_seeds([*rows, synthetic], target)

    before_ids = {c.chunk_id for c in before}
    after_ids = {c.chunk_id for c in after}
    changed = len(after_ids - before_ids)
    print(f"\nstability: {len(before)} chunks before, {len(after)} after")
    print(f"  unchanged chunks reusable from cache: {len(before_ids & after_ids)}")
    print(f"  chunks that changed (must be 1): {changed}")

    # A revision bump must likewise invalidate exactly one chunk, and only via
    # content_key -- the chunk's identity must not move.
    bumped = [dict(row) for row in rows]
    victim = sorted(r["url"] for r in rows)[len(rows) // 2]
    for row in bumped:
        if row["url"] == victim:
            row["revision_count"] = (row.get("revision_count") or 0) + 1
    rebumped = chunk_seeds(bumped, target)
    moved_ids = {c.chunk_id for c in rebumped} - before_ids
    stale = {c.content_key for c in rebumped} - {c.content_key for c in before}
    print(f"  revision bump on 1 page -> identities moved: {len(moved_ids)} (must be 0)")
    print(f"  revision bump on 1 page -> chunks to re-crawl: {len(stale)} (must be 1)")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--target", type=int, default=DEFAULT_TARGET)
    parser.add_argument("--output", type=Path, help="write the chunk manifest here")
    parser.add_argument(
        "--stability-check",
        action="store_true",
        help="verify an insertion perturbs exactly one chunk (design.md §2.5)",
    )
    args = parser.parse_args(argv)

    rows = load_seeds(args.seeds)
    print(f"seeds: {len(rows)} from {args.seeds}")
    chunks = chunk_seeds(rows, args.target)
    _report(chunks)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(
                {
                    "target": args.target,
                    "seed_count": len(rows),
                    "chunks": [asdict(c) for c in chunks],
                },
                indent=1,
            )
        )
        print(f"wrote manifest to {args.output}")

    if args.stability_check and stability_check(rows, args.target) != 1:
        print("\nFAIL: an insertion perturbed more than one chunk", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
