"""Draw a stratified, reproducible page sample from a seed list.

Phase 2 needs cost figures that generalise, and Phase 1's set deliberately did
not: it was the ten heaviest/most pathological pages on the wiki, so its
38 MB / 37 pages says nothing about the other 25,503. This samples across the
strata that actually drive cost -- SCP series, tales, hubs, GOI formats, art,
guides -- so bytes/page can be extrapolated honestly.

Selection is seeded and sorted, so the same seed list always yields the same
sample and two runs are comparable.
"""

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from scpwiki.profile import PHASE1_SLUGS

SERIES_SIZE = 1000
# The wiki's real numbering is series I-X (scp-001 .. scp-9999), ~1000 pages each.
# Exactly 9 pages carry larger numbers (joke articles such as scp-2128046979);
# bucketing those by n // 1000 invented 9 single-page strata and crowded out the
# proportional sample.
MAX_SERIES_NUMBER = 10_000


def stratum_of(row: dict[str, Any]) -> str:
    """Classify a page into the stratum that best predicts its cost."""
    slug = row["url"].rsplit("/", 1)[-1]
    tags = set(row.get("tags") or [])
    category = row.get("category")

    if category == "art":
        return "art"
    if category == "fragment":
        return "fragment"
    if category in ("theme", "component"):
        return "theme-component"
    if match := re.fullmatch(r"scp-(\d+)(?:-[a-z]+)?", slug):
        number = int(match.group(1))
        if number >= MAX_SERIES_NUMBER:
            return "scp-nonstandard"
        return f"scp-series-{number // SERIES_SIZE + 1:02d}"
    if "hub" in tags or slug.endswith("-hub"):
        return "hub"
    if "goi-format" in tags:
        return "goi-format"
    if "tale" in tags:
        return "tale"
    if tags & {"guide", "essay", "information"}:
        return "guide"
    if ":" in slug:
        return "namespaced"
    return "other"


def sample(
    rows: list[dict[str, Any]], total: int, seed: int, *, pin: list[str]
) -> list[str]:
    """Pick ~`total` slugs spread across strata, always including `pin`.

    Strata are sampled proportionally to their share of the corpus but with a
    floor, so a small stratum (art, GOI formats) is still represented rather than
    rounded away.
    """
    by_stratum: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        by_stratum[stratum_of(row)].append(row["url"].rsplit("/", 1)[-1])

    pinned = [s for s in pin]
    budget = total - len(pinned)
    rng = random.Random(seed)
    strata = sorted(by_stratum)
    floor = 1

    weights = {s: len(by_stratum[s]) for s in strata}
    corpus = sum(weights.values())
    quota = {s: max(floor, round(budget * weights[s] / corpus)) for s in strata}

    seen = set(pinned)
    available = {
        s: sorted(set(by_stratum[s]) - seen) for s in strata
    }
    # Clamp each quota to what the stratum can actually supply, then settle the
    # difference against the budget so the sample really lands on `total`.
    for stratum in strata:
        quota[stratum] = min(quota[stratum], len(available[stratum]))

    def adjust(delta: int) -> None:
        """Add (delta>0) or remove (delta<0) `delta` slots, largest strata first."""
        order = sorted(strata, key=lambda s: -weights[s])
        while delta:
            moved = False
            for stratum in order:
                if delta > 0 and quota[stratum] < len(available[stratum]):
                    quota[stratum] += 1; delta -= 1; moved = True
                elif delta < 0 and quota[stratum] > floor:
                    quota[stratum] -= 1; delta += 1; moved = True
                if not delta:
                    return
            if not moved:
                return  # corpus exhausted, or every stratum already at the floor

    adjust(budget - sum(quota.values()))

    chosen: list[str] = list(pinned)
    for stratum in strata:
        for slug in rng.sample(available[stratum], quota[stratum]):
            chosen.append(slug)
            seen.add(slug)
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--total", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--pin-phase1",
        action="store_true",
        help="always include the Phase 1 set, so regressions are visible",
    )
    args = parser.parse_args(argv)

    rows = [
        json.loads(line)
        for line in args.seeds.read_text().splitlines()
        if line.strip()
    ]
    pin = PHASE1_SLUGS if args.pin_phase1 else []
    slugs = sample(rows, args.total, args.seed, pin=pin)

    by_slug = {r["url"].rsplit("/", 1)[-1]: r for r in rows}
    counts = Counter(stratum_of(by_slug[s]) for s in slugs if s in by_slug)
    print(f"sampled {len(slugs)} slugs across {len(counts)} strata")
    for stratum, n in sorted(counts.items()):
        print(f"  {stratum:22} {n:3}")
    args.output.write_text("\n".join(slugs) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
