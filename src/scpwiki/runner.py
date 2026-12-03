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
import collections
import json
import re
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

import yaml

from scpwiki.chunk import Chunk, chunk_seeds
from scpwiki.chunkstore import ChunkStore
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


def chunk_archive_dir(work: Path, chunk: Chunk) -> Path:
    """Where a chunk's WARCs live: one archive directory per chunk."""
    return work / "collections" / f"chunk-{chunk.chunk_id}" / "archive"


def read_restored_record(work: Path, chunk: Chunk) -> dict:
    """The record that travelled with a chunk in its bundle, if any.

    A run resuming on a fresh host has no local manifest, so this is how it learns
    which pages a stored partial chunk still needs. Without it the restore path
    would fetch the partial WARCs and then re-crawl the whole chunk anyway, which
    is the waste the repair design exists to avoid.
    """
    path = chunk_archive_dir(work, chunk).parent / "chunk.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text())
    except ValueError:
        return {}


def load_manifest(work: Path) -> dict:
    path = work / MANIFEST
    return json.loads(path.read_text()) if path.exists() else {"chunks": {}}


def save_manifest(work: Path, manifest: dict) -> None:
    (work / MANIFEST).write_text(json.dumps(manifest, indent=1))


def publish_chunk(
    store: "ChunkStore | None", chunk: Chunk, work: Path, record: dict
) -> None:
    """Store a finished chunk, marking whether its capture was complete.

    Partial chunks are stored too, deliberately: their good pages are worth
    keeping, and the completeness flag in the object's metadata is what stops a
    later run reusing one as if it were whole.
    """
    if store is None:
        return
    archive = chunk_archive_dir(work, chunk)
    if not archive.is_dir():
        return
    try:
        key = store.upload(
            chunk,
            archive,
            json.dumps(record, indent=1).encode(),
            incomplete_pages=record.get("incomplete_pages") or None,
        )
    except Exception as exc:  # noqa: BLE001 - a bucket problem must not lose a crawl
        print(f"    ! upload failed ({exc}); chunk kept locally", flush=True)
        return
    state = "complete" if not record.get("incomplete_pages") else "partial"
    print(f"    uploaded {state} chunk -> {key}", flush=True)


def _run_pass(
    profile: Profile,
    work: Path,
    image: str,
    collection: str,
    seeds: list[str],
    *,
    workers: int,
    repair: bool,
    tag: str,
) -> tuple[int, float, set[str]]:
    """Run one crawler invocation into `collection`.

    Returns (exit code, seconds, pages this pass captured incompletely). Writing
    every pass into the same collection keeps a chunk a single artifact: its WARCs
    all land in one archive directory, which is what gets uploaded to S3 and what
    `warc2zim` is handed.
    """
    config = build_config(
        profile, seeds, collection, workers=workers, repair=repair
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
    repair_only: list[str] | None = None,
) -> dict:
    """Crawl one chunk, then immediately re-crawl any page captured partially.

    `repair_only` resumes a chunk left `incomplete` by an earlier run: the main
    pass is skipped entirely and just those pages are re-crawled, into the same
    collection, so every page that was already captured is kept. Without it a
    resume would re-crawl the whole chunk to fix two pages, discarding the other
    eighteen captures to no purpose.

    A page that outruns its load budget is still recorded as crawled and the chunk
    still exits 0, so without this the partial capture is banked as success. We
    repair in place rather than retrying the chunk: re-running all ~20 pages to
    fix two of them wastes most of the work, and because the slowness is the
    site's rather than the page's, a full re-crawl would likely just produce a
    different set of slow pages and never converge.
    """
    collection = f"chunk-{chunk.chunk_id}"
    repaired: list[str] = []
    rounds = 0

    if repair_only:
        code, seconds, incomplete = 0, 0.0, set(repair_only)
    else:
        # Crom indexes pages under http://<host>/<slug>; the crawl must seed the
        # canonical https URL instead, so map each chunk URL back through its slug.
        seeds = [profile.seed_url(slugs[url]) for url in chunk.urls]
        code, seconds, incomplete = _run_pass(
            profile, work, image, collection, seeds,
            workers=workers, repair=False, tag="main",
        )
    while code == 0 and incomplete and rounds < repair_rounds:
        rounds += 1
        targets = sorted(incomplete)
        print(f"    repairing {len(targets)} partially captured page(s), "
              f"round {rounds}", flush=True)
        # One worker and no link following: the page gets the whole browser and
        # a scope of exactly itself.
        repair_code, repair_seconds, still = _run_pass(
            profile, work, image, collection, targets,
            workers=1, repair=True,
            tag=f"repair{int(time.time())}-{rounds}",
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
    parser.add_argument(
        "--crawler-version",
        default="1.15.4",
        help="folded into the cache key, since a crawler upgrade can change "
        "what a capture looks like",
    )
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument(
        "--s3-url-file",
        type=Path,
        help="file holding the kiwixstorage S3 URL. Never passed as a value: the "
        "URL carries the secret key in its query string",
    )
    parser.add_argument(
        "--no-s3",
        action="store_true",
        help="ignore the chunk cache even if credentials are available",
    )
    parser.add_argument(
        "--repair-rounds",
        type=int,
        default=2,
        help="how many times to re-crawl a chunk's partially captured pages "
        "before giving up on them (default 2)",
    )
    parser.add_argument(
        "--fail-on-incomplete",
        action="store_true",
        help="exit non-zero if any chunk is still incomplete after repair, rather "
        "than building a ZIM with known gaps (recommended for a production run)",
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

    store: ChunkStore | None = None
    if not args.no_s3:
        try:
            store = ChunkStore.from_file(
                args.s3_url_file, profile.zim_name, args.crawler_version
            )
            store.check()
            print(f"chunk cache: {store}")
        except Exception as exc:  # noqa: BLE001 - run locally if the bucket is out
            print(f"chunk cache unavailable ({exc}); running without it")
            store = None
    print(f"{len(selected)} pages -> {len(chunks)} chunks (target {args.target})")

    for index, chunk in enumerate(chunks, 1):
        record = manifest["chunks"].get(chunk.chunk_id, {})
        unchanged = record.get("content_key") == chunk.content_key
        if record.get("status") == "done" and unchanged:
            print(f"[{index}/{len(chunks)}] {chunk.chunk_id} already done, skipping")
            continue

        # An `incomplete` chunk has good captures for most of its pages; only the
        # recorded partial ones need another go.
        # A complete copy in the bucket means this chunk never has to be crawled
        # again -- the point of the cache (docs/design.md §2.5).
        from_cache_repair: list[str] | None = None
        if store is not None and record.get("status") != "done":
            archive = chunk_archive_dir(chunk=chunk, work=args.work)
            if store.is_reusable(chunk) and store.download(chunk, archive.parent):
                manifest["chunks"][chunk.chunk_id] = {
                    **asdict(chunk), "status": "done", "exit_code": 0,
                    "attempts": record.get("attempts", 0), "seconds": 0.0,
                    "repair_rounds": 0, "repaired_pages": [],
                    "incomplete_pages": [], "from_cache": True,
                }
                save_manifest(args.work, manifest)
                print(f"[{index}/{len(chunks)}] {chunk.chunk_id} "
                      f"restored from cache, not crawled")
                continue
            if store.fetch_for_repair(chunk) and store.download(
                chunk, archive.parent, complete=False
            ):
                # fetch_for_repair matched the incomplete cache key, so the copy
                # is known partial. Take the page list as authoritative and do not
                # consult the bundle's `status` field, which can be stale: it is
                # whatever the producing run happened to write.
                restored = read_restored_record(args.work, chunk)
                cached_pending = [
                    page
                    for page in restored.get("incomplete_pages") or []
                    if isinstance(page, str)
                ]
                record = {**restored, **record} if restored else record
                manifest["chunks"].setdefault(chunk.chunk_id, record)
                if cached_pending:
                    from_cache_repair = sorted(set(cached_pending))
                    print(f"[{index}/{len(chunks)}] {chunk.chunk_id} partial copy "
                          f"fetched; repairing {len(from_cache_repair)} page(s), "
                          f"keeping {chunk.size - len(from_cache_repair)} capture(s)")
                else:
                    # Partial but we do not know which pages: a full re-crawl is
                    # the only safe option.
                    print(f"[{index}/{len(chunks)}] {chunk.chunk_id} partial copy "
                          f"fetched but no page list; re-crawling in full")

        resume_pages: list[str] | None = from_cache_repair
        if resume_pages is None and (
            record.get("status") == "incomplete"
            and record.get("content_key") == chunk.content_key
            and record.get("incomplete_pages")
        ):
            resume_pages = list(record["incomplete_pages"])
            print(f"[{index}/{len(chunks)}] {chunk.chunk_id} incomplete: "
                  f"repairing {len(resume_pages)} page(s) only, "
                  f"keeping {chunk.size - len(resume_pages)} existing capture(s)")

        attempts = record.get("attempts", 0)
        while attempts <= args.retries:
            attempts += 1
            # Say what this attempt will actually crawl, not the chunk's size:
            # a repair pass touches a handful of pages, and a log line claiming
            # "23 pages" when one is being fetched is how time gets wasted.
            scope = (
                f"repair {len(resume_pages)} page(s)" if resume_pages
                else f"{chunk.size} pages"
            )
            print(
                f"[{index}/{len(chunks)}] {chunk.chunk_id} "
                f"({scope}) attempt {attempts}",
                flush=True,
            )
            outcome = crawl_chunk(
                profile, chunk, args.work, args.image,
                workers=args.workers, slugs=slugs,
                repair_rounds=0 if args.allow_incomplete else args.repair_rounds,
                repair_only=resume_pages,
            )
            if resume_pages:
                # Carry forward what earlier passes already fixed, and fall back
                # to a full re-crawl next time if repairing stops helping.
                outcome["repaired_pages"] = sorted(
                    set(outcome["repaired_pages"]) | set(record.get("repaired_pages", []))
                )
                outcome["seconds"] = round(
                    outcome["seconds"] + record.get("seconds", 0), 1
                )
                resume_pages = None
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
            if status in ("done", "incomplete"):
                publish_chunk(store, chunk, args.work, manifest["chunks"][chunk.chunk_id])
            if status == "done":
                break

    states = collections.Counter(
        c.get("status", "?") for c in manifest["chunks"].values()
    )
    total_seconds = sum(c.get("seconds", 0) for c in manifest["chunks"].values())
    print(f"\n{states['done']}/{len(chunks)} chunks done in {total_seconds:.0f}s total")
    for state in ("incomplete", "failed"):
        if not states[state]:
            continue
        print(f"{states[state]} chunk(s) {state}:")
        for cid, c in manifest["chunks"].items():
            if c.get("status") != state:
                continue
            pages = c.get("incomplete_pages") or []
            print(f"  {cid} ({len(pages)} page(s)) — re-running repairs only these")
    if states["failed"]:
        return 1
    if states["incomplete"]:
        print("\nIncomplete chunks keep their good captures; re-running this "
              "command repairs only the pages listed above.")
        return 1 if args.fail_on_incomplete else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
