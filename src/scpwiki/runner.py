"""Run a crawl as a sequence of resumable chunks, then build one ZIM.

This is the prototype of what becomes zimit's chunked mode (docs/design.md §2.4).
Each chunk is crawled into its own collection directory and recorded in a
manifest, so a crashed or killed run resumes at the first unfinished chunk
instead of starting over. `warc2zim` runs once at the end over every chunk's
archive directory.

Chunk-level state is intentionally belt *and* braces: browsertrix saves its own
state inside a chunk too (R0), so a chunk that dies part-way resumes rather than
restarting.
"""

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

import yaml

from scpwiki.chunk import Chunk, chunk_seeds
from scpwiki.crawlconfig import build_config
from scpwiki.profile import PROFILES, Profile

MANIFEST = "manifest.json"

# browsertrix logs these when a page outruns its load budget. It then moves on,
# records the page as crawled and still exits 0 -- so the page is captured
# *incompletely* and nothing in the exit status says so. Measured on the Phase 2
# run: 6 of 8 chunks exited 0 with 38 such events across 19 pages, which is how
# 47 of 50 contributor avatars went missing from one page. Left undetected, the
# S3 cache (docs/design.md §2.5) would then store and reuse that partial chunk
# indefinitely, making the loss permanent.
INCOMPLETE_PAGE_PATTERNS = re.compile(
    r"Page load timed out|Skipping behaviors for slow page"
)


def _log_files(work: Path, collection: str) -> set[Path]:
    log_dir = work / "collections" / collection / "logs"
    return set(log_dir.glob("*.log")) if log_dir.is_dir() else set()


def find_incomplete_pages(logs: set[Path]) -> set[str]:
    """Pages the crawler captured incompletely, from the logs of one pass.

    Scoped to a single pass's log files on purpose: the crawler appends a new log
    per run, and scanning all of them would keep re-reporting a page that an
    earlier pass flagged and a later one already repaired.
    """
    pages: set[str] = set()
    for log in sorted(logs):
        with log.open(errors="replace") as handle:
            for line in handle:
                if not INCOMPLETE_PAGE_PATTERNS.search(line):
                    continue
                try:
                    pages.add(json.loads(line)["details"]["page"])
                except (ValueError, KeyError, TypeError):
                    pages.add("<unparsed>")
    return pages


def _run_pass(
    profile: Profile,
    work: Path,
    image: str,
    collection: str,
    seeds: list[str],
    *,
    workers: int,
    patient: bool,
    tag: str,
) -> tuple[int, float, set[str]]:
    """Run one crawler invocation into `collection`.

    Returns (exit code, seconds, pages this pass captured incompletely). Writing
    every pass into the same collection keeps a chunk a single artifact: its WARCs
    all land in one archive directory, which is what gets uploaded to S3 and what
    `warc2zim` is handed.
    """
    config = build_config(
        profile, seeds, collection, workers=workers, patient=patient
    )
    config_path = work / f"{collection}.{tag}.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False, width=200))

    before = _log_files(work, collection)
    started = time.monotonic()
    result = subprocess.run(  # noqa: S603
        [
            "docker", "run", "--rm",
            "--name", f"{collection}-{tag}",
            "-v", f"{work}:/crawls",
            "--shm-size", "2g",
            image,
            "crawl", "--config", f"/crawls/{config_path.name}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    (work / f"{collection}.{tag}.log").write_text(result.stdout + result.stderr)
    new_logs = _log_files(work, collection) - before
    return result.returncode, time.monotonic() - started, find_incomplete_pages(new_logs)


def crawl_chunk(
    profile: Profile,
    chunk: Chunk,
    work: Path,
    image: str,
    *,
    workers: int,
    slugs: dict[str, str],
    repair_rounds: int = 2,
) -> dict:
    """Crawl one chunk, then immediately re-crawl any page captured partially.

    A page that outruns its load budget is still recorded as crawled and the chunk
    still exits 0, so without this the partial capture is banked as success. We
    repair in place rather than retrying the chunk: re-running all ~20 pages to
    fix two of them wastes most of the work, and because the slowness is the
    site's rather than the page's, a full re-crawl would likely just produce a
    different set of slow pages and never converge.
    """
    collection = f"chunk-{chunk.chunk_id}"
    # Crom indexes pages under http://<host>/<slug>; the crawl must seed the
    # canonical https URL instead, so map each chunk URL back through its slug.
    seeds = [profile.seed_url(slugs[url]) for url in chunk.urls]

    code, seconds, incomplete = _run_pass(
        profile, work, image, collection, seeds,
        workers=workers, patient=False, tag="main",
    )
    repaired: list[str] = []
    rounds = 0
    while code == 0 and incomplete and rounds < repair_rounds:
        rounds += 1
        targets = sorted(incomplete)
        print(f"    repairing {len(targets)} partially captured page(s), "
              f"round {rounds}", flush=True)
        # One worker and a patient budget: a slow page gets the whole browser.
        repair_code, repair_seconds, still = _run_pass(
            profile, work, image, collection, targets,
            workers=1, patient=True, tag=f"repair{rounds}",
        )
        seconds += repair_seconds
        if repair_code != 0:
            code = repair_code
            break
        repaired += [page for page in targets if page not in still]
        incomplete = still

    return {
        "exit_code": code,
        "seconds": round(seconds, 1),
        "repair_rounds": rounds,
        "repaired_pages": sorted(set(repaired)),
        "incomplete_pages": sorted(incomplete),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="en", choices=sorted(PROFILES))
    parser.add_argument("--seeds", type=Path, required=True, help="seeds JSONL")
    parser.add_argument("--slugs", type=Path, required=True, help="slugs to crawl")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--target", type=int, default=20, help="pages per chunk")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--image", default="local-zimit-proc:latest")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument(
        "--repair-rounds",
        type=int,
        default=2,
        help="how many times to re-crawl a chunk's partially captured pages "
        "before giving up on them (default 2)",
    )
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="accept chunks whose pages outran their load budget (default: retry "
        "them, since exit 0 does not mean the content is complete)",
    )
    args = parser.parse_args(argv)

    profile = PROFILES[args.profile]
    wanted = {
        line.strip()
        for line in args.slugs.read_text().splitlines()
        if line.strip()
    }
    rows = [
        json.loads(line)
        for line in args.seeds.read_text().splitlines()
        if line.strip()
    ]
    # Keep the canonical URL as the chunking key, but remember the slug so the
    # crawl seeds the canonical host rather than whatever Crom indexed.
    selected = [r for r in rows if r["url"].rsplit("/", 1)[-1] in wanted]
    slugs = {r["url"]: r["url"].rsplit("/", 1)[-1] for r in selected}
    missing = wanted - set(slugs.values())
    if missing:
        print(f"warning: {len(missing)} slugs not in the seed list: "
              f"{sorted(missing)[:5]}", file=sys.stderr)

    chunks = chunk_seeds(selected, args.target)
    args.work.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(args.work)
    print(f"{len(selected)} pages -> {len(chunks)} chunks (target {args.target})")

    for index, chunk in enumerate(chunks, 1):
        record = manifest["chunks"].get(chunk.chunk_id, {})
        if record.get("status") == "done" and record.get(
            "content_key"
        ) == chunk.content_key:
            print(f"[{index}/{len(chunks)}] {chunk.chunk_id} already done, skipping")
            continue

        attempts = record.get("attempts", 0)
        while attempts <= args.retries:
            attempts += 1
            print(
                f"[{index}/{len(chunks)}] {chunk.chunk_id} "
                f"({chunk.size} pages) attempt {attempts}",
                flush=True,
            )
            outcome = crawl_chunk(
                profile, chunk, args.work, args.image,
                workers=args.workers, slugs=slugs,
                repair_rounds=0 if args.allow_incomplete else args.repair_rounds,
            )
            if outcome["exit_code"] != 0:
                status = "failed"
            elif outcome["incomplete_pages"] and not args.allow_incomplete:
                status = "incomplete"
            else:
                status = "done"
            manifest["chunks"][chunk.chunk_id] = {
                **asdict(chunk), **outcome,
                "status": status,
                "attempts": attempts,
            }
            save_manifest(args.work, manifest)
            detail = ""
            if outcome["repaired_pages"]:
                detail += f", repaired {len(outcome['repaired_pages'])}"
            if outcome["incomplete_pages"]:
                detail += f", {len(outcome['incomplete_pages'])} still partial"
            print(f"    exit {outcome['exit_code']} in {outcome['seconds']:.0f}s "
                  f"-> {status}{detail}")
            if status == "done":
                break

    done = sum(
        1 for c in manifest["chunks"].values() if c.get("status") == "done"
    )
    failed = [
        cid for cid, c in manifest["chunks"].items() if c.get("status") != "done"
    ]
    total_seconds = sum(c.get("seconds", 0) for c in manifest["chunks"].values())
    print(f"\n{done}/{len(chunks)} chunks done in {total_seconds:.0f}s total")
    if failed:
        print(f"FAILED chunks: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
