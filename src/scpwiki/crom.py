"""Enumerate a Wikidot branch's pages from the Crom GraphQL API.

Crom (https://crom.avn.sh) indexes every SCP branch plus the Wanderers' Library,
Backrooms and friends. We use it purely as an *index*: it tells us which pages
exist and how often each has been revised. Content always comes from the crawl,
never from here, so a stale Crom costs us a few missing or extra pages, not
correctness.

`revision_count` is what makes chunk reuse precise (see docs/design.md §2.5): a
chunk may be served from the cache only while its pages' revisions are unchanged.
"""

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

CROM_ENDPOINT = "https://api.crom.avn.sh/graphql"
PAGE_SIZE = 100
MAX_ATTEMPTS = 8
RETRY_BASE_DELAY = 2.0
# Crom throttles on request *frequency*, not just the cost budget, and says so via
# a GraphQL error rather than an HTTP status. Pace ourselves so we rarely trip it.
REQUEST_INTERVAL = 0.5
# e.g. "You're making requests too often! Please wait for 2 seconds."
THROTTLE_RE = re.compile(r"too often|please wait for (\d+)", re.IGNORECASE)

# Crom's own base URL for each branch, as reported by its `sites` query. These are
# http:// and un-prefixed on purpose: that is the form Crom indexes under, and it
# is NOT the host we crawl (see CANONICAL_HOST in profiles).
BRANCHES = {
    "en": "http://scp-wiki.wikidot.com",
    "fr": "http://fondationscp.wikidot.com",
    "cn": "http://scp-wiki-cn.wikidot.com",
}

PAGES_QUERY = """
query Pages($baseUrl: [URL!]!, $first: Int!, $after: ID) {
  pages(filter: {anyBaseUrl: $baseUrl}, first: $first, after: $after) {
    edges {
      node {
        url
        wikidotInfo {
          title
          category
          rating
          voteCount
          commentCount
          tags
          wikidotId
          createdAt
          revisionCount
        }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
  rateLimit { cost remaining resetAt }
}
"""


class CromError(RuntimeError):
    pass


def _throttle_delay(errors: list[dict[str, Any]]) -> float | None:
    """Return how long to wait if `errors` is Crom throttling us, else None.

    Crom reports throttling inside the GraphQL `errors` array, not as an HTTP
    status, so it is indistinguishable from a query bug unless we read the
    message. Treating every GraphQL error as fatal is what killed the first
    enumeration run at 12,700 pages.
    """
    for error in errors:
        match = THROTTLE_RE.search(error.get("message", ""))
        if match:
            return float(match.group(1)) + 1.0 if match.group(1) else RETRY_BASE_DELAY
    return None


def _post(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    """POST a GraphQL query, retrying throttling and transport errors."""
    body = json.dumps({"query": query, "variables": variables}).encode()
    last_error: Exception | str | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        request = urllib.request.Request(  # noqa: S310 - fixed https endpoint
            CROM_ENDPOINT,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": (
                    "scpwiki-enumerator "
                    "(+https://github.com/openzim/zim-requests/issues/402)"
                ),
            },
        )
        delay = RETRY_BASE_DELAY * attempt
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                payload = json.load(response)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
        else:
            errors = payload.get("errors")
            if not errors:
                return payload["data"]
            throttle = _throttle_delay(errors)
            if throttle is None:
                # Not throttling: a malformed query will never succeed on retry.
                raise CromError(f"Crom returned errors: {errors}")
            last_error, delay = f"throttled: {errors}", throttle
        print(
            f"  ! attempt {attempt}/{MAX_ATTEMPTS} failed ({last_error}), "
            f"retrying in {delay:.0f}s",
            file=sys.stderr,
            flush=True,
        )
        time.sleep(delay)
    raise CromError(f"Crom gave up after {MAX_ATTEMPTS} attempts: {last_error}")


def iter_pages(
    base_url: str, start_cursor: str | None = None, already: int = 0
) -> Iterator[tuple[list[dict[str, Any]], str | None]]:
    """Yield (batch, cursor_after_batch) for every page Crom knows for `base_url`.

    Yielding a batch together with the cursor that follows it lets the caller
    checkpoint, so an interrupted enumeration resumes instead of restarting. The
    cursor is yielded *after* the batch it follows, so a crash between the two
    re-fetches one batch rather than skipping one.
    """
    cursor = start_cursor
    seen = already
    while True:
        data = _post(
            PAGES_QUERY,
            {"baseUrl": [base_url], "first": PAGE_SIZE, "after": cursor},
        )
        pages = data["pages"]
        batch = []
        for edge in pages["edges"]:
            node = edge["node"]
            info = node.get("wikidotInfo") or {}
            batch.append(
                {
                    "url": node["url"],
                    "title": info.get("title"),
                    "category": info.get("category"),
                    "rating": info.get("rating"),
                    "vote_count": info.get("voteCount"),
                    "comment_count": info.get("commentCount"),
                    "tags": info.get("tags") or [],
                    "wikidot_id": info.get("wikidotId"),
                    "created_at": info.get("createdAt"),
                    "revision_count": info.get("revisionCount"),
                }
            )
        seen += len(batch)
        page_info = pages["pageInfo"]
        has_next = page_info["hasNextPage"]
        cursor = page_info["endCursor"] if has_next else None
        limit = data["rateLimit"]
        print(
            f"  …{seen} pages (rate limit {limit['remaining']} left)",
            file=sys.stderr,
            flush=True,
        )
        yield batch, cursor
        if not has_next:
            return
        time.sleep(REQUEST_INTERVAL)


def _dedup_into(partial: Path, output: Path) -> int:
    """Move `partial` to `output`, dropping any URL seen more than once.

    A resume re-fetches the batch that straddled the interruption, so duplicates
    are expected and harmless; they just must not reach the seed list.
    """
    seen: set[str] = set()
    written = 0
    with partial.open() as source, output.open("w") as target:
        for line in source:
            if not line.strip():
                continue
            url = json.loads(line)["url"]
            if url in seen:
                continue
            seen.add(url)
            target.write(line)
            written += 1
    partial.unlink()
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("branch", choices=sorted(BRANCHES), help="branch to enumerate")
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="JSONL file to write (one page per line)",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="continue from the last checkpoint instead of starting over",
    )
    args = parser.parse_args(argv)

    base_url = BRANCHES[args.branch]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    partial = args.output.with_suffix(args.output.suffix + ".partial")
    checkpoint = args.output.with_suffix(args.output.suffix + ".cursor")

    cursor: str | None = None
    already = 0
    mode = "w"
    if args.resume and checkpoint.exists() and partial.exists():
        state = json.loads(checkpoint.read_text())
        cursor, already = state["cursor"], state["count"]
        mode = "a"
        print(f"Resuming at {already} pages", file=sys.stderr)
    elif args.resume:
        print("Nothing to resume from, starting fresh", file=sys.stderr)

    print(f"Enumerating {args.branch} ({base_url})", file=sys.stderr)
    count = already
    with partial.open(mode) as handle:
        for batch, next_cursor in iter_pages(base_url, cursor, already):
            for page in batch:
                handle.write(json.dumps(page, ensure_ascii=False) + "\n")
            count += len(batch)
            # Flush the data before recording the cursor past it: the failure we
            # can tolerate is re-fetching a batch, not silently skipping one.
            handle.flush()
            if next_cursor is None:
                break
            checkpoint.write_text(json.dumps({"cursor": next_cursor, "count": count}))

    written = _dedup_into(partial, args.output)
    checkpoint.unlink(missing_ok=True)
    print(
        f"Wrote {written} unique pages to {args.output}"
        + (f" ({count - written} duplicates from resume dropped)" if count != written else ""),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
