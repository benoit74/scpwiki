"""Emit a browsertrix-crawler YAML config for one chunk.

Launching from a config file rather than CLI flags is deliberate: R0 found that the
crawler merges saved state into its *original config*, so a crawl started from flags
produces a state file with no seeds or scope in it and cannot be resumed without
replaying every flag by hand (experiments/r0-savestate/FINDINGS.md finding 1).
"""

import argparse
import sys
from pathlib import Path

import yaml

from scpwiki.profile import PROFILES, Profile


def build_config(
    profile: Profile,
    seeds: list[str],
    collection: str,
    *,
    depth: int = 100,
    workers: int = 2,
    max_pages: int | None = None,
    repair: bool = False,
    seed_slugs: list[str] | None = None,
) -> dict:
    """Build the crawl config for one chunk of `seeds`.

    `repair` is for the pass that re-crawls the handful of pages a previous pass
    captured partially. It differs only in scope: exactly the pages given, with no
    link following.

    Every timeout is left at the crawler's own default on purpose. Measurements
    showed the failing page loads were stalls rather than slow pages -- the same
    page took 321s and failed, then 8.6s and succeeded with identical settings --
    so no timeout value is the right answer. The stall sits somewhere between the
    crawler and the browser where we cannot see it, and retrying is what clears
    it. Tuning timeouts against that is tuning against noise.
    """
    # A repair pass must fetch exactly the pages it is given. Leaving link
    # following on makes it re-walk the whole offset chain of whatever it is
    # repairing -- seeding one `/target-audience/offset/14` produced a 14-page
    # crawl -- and those neighbours were already captured by the main pass. What
    # went wrong on a partial page is its subresources, not chain discovery.
    if repair:
        depth = 0
    return {
        "collection": collection,
        "seeds": seeds,
        # Only offset URLs are in scope for link following, so depth is consumed
        # purely by chain walking.
        "scopeType": "custom",
        # No link following on a repair pass: see the `repair` note above.
        # Otherwise follow only these seeds' own offset chains.
        "include": [] if repair else [profile.offset_include(seed_slugs)],
        "exclude": profile.excludes,
        "depth": depth,
        "extraHops": 0,
        "workers": workers,
        # A guard rail, not a budget: if the include regex were ever wrong, this is
        # what stops us hammering a fragile host instead of crawling the wiki.
        "maxPageLimit": max_pages or (len(seeds) * 30 + 100),
        # Wikidot times out and 503s under normal use (#402 passim), so retry
        # generously and wait patiently rather than treating a blip as a failure.
        "maxPageRetries": 4,
        "failOnFailedSeed": False,
        # R0: state is saved inside the chunk too, so a chunk that dies part-way
        # resumes instead of restarting.
        "saveState": "always",
        "saveStateInterval": 60,
        "generateCDX": True,
        "logging": "stats",
        # Ads were 21.2% of the Phase 1 ZIM's bytes and zimit's /etc/hosts
        # blocklist did not catch them, so block explicitly as well as via
        # blockAds (Stephen Black's list), which costs nothing extra.
        "blockRules": profile.block_rules(),
        "blockAds": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="en", choices=sorted(PROFILES))
    parser.add_argument("--slugs", help="comma-separated page slugs")
    parser.add_argument("--slugs-file", type=Path, help="file of slugs, one per line")
    parser.add_argument("--collection", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--depth", type=int, default=100)
    args = parser.parse_args(argv)

    profile = PROFILES[args.profile]
    slugs: list[str] = []
    if args.slugs:
        slugs += [s.strip() for s in args.slugs.split(",") if s.strip()]
    if args.slugs_file:
        slugs += [
            line.strip()
            for line in args.slugs_file.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
    if not slugs:
        parser.error("no slugs given")

    config = build_config(
        profile,
        [profile.seed_url(slug) for slug in slugs],
        args.collection,
        depth=args.depth,
        workers=args.workers,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(yaml.safe_dump(config, sort_keys=False, width=200))
    print(f"wrote {args.output} ({len(slugs)} seeds)")
    print(f"  include: {config['include'][0]}")
    print(f"  maxPageLimit guard: {config['maxPageLimit']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
