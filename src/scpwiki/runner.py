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


def load_manifest(work: Path) -> dict:
    path = work / MANIFEST
    return json.loads(path.read_text()) if path.exists() else {"chunks": {}}


def save_manifest(work: Path, manifest: dict) -> None:
    path = work / MANIFEST
    path.write_text(json.dumps(manifest, indent=1))


def crawl_chunk(
    profile: Profile,
    chunk: Chunk,
    work: Path,
    image: str,
    *,
    workers: int,
    slugs: dict[str, str],
) -> tuple[int, float]:
    """Crawl one chunk in its own collection. Returns (exit code, seconds)."""
    collection = f"chunk-{chunk.chunk_id}"
    # Crom indexes pages under http://<host>/<slug>; the crawl must seed the
    # canonical https URL instead, so map each chunk URL back through its slug.
    config = build_config(
        profile,
        [profile.seed_url(slugs[url]) for url in chunk.urls],
        collection,
        workers=workers,
    )
    config_path = work / f"{collection}.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False, width=200))

    started = time.monotonic()
    result = subprocess.run(
        [
            "docker", "run", "--rm",
            "--name", collection,
            "-v", f"{work}:/crawls",
            "--shm-size", "2g",
            image,
            "crawl", "--config", f"/crawls/{config_path.name}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    (work / f"{collection}.log").write_text(result.stdout + result.stderr)
    return result.returncode, time.monotonic() - started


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
            code, seconds = crawl_chunk(
                profile, chunk, args.work, args.image,
                workers=args.workers, slugs=slugs,
            )
            manifest["chunks"][chunk.chunk_id] = {
                **asdict(chunk),
                "status": "done" if code == 0 else "failed",
                "exit_code": code,
                "attempts": attempts,
                "seconds": round(seconds, 1),
            }
            save_manifest(args.work, manifest)
            print(f"    exit {code} in {seconds:.0f}s")
            if code == 0:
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
