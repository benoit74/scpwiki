"""Tests for the chunk store's keying, which decides cache hits and misses.

The S3 round trip itself needs real credentials and is a Phase 2 exit criterion;
these cover the pure logic that decides whether a stored chunk is reused.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scpwiki.chunk import Chunk  # noqa: E402
from scpwiki.chunkstore import cache_key, object_key  # noqa: E402

CHUNK = Chunk(chunk_id="aaaa1111bbbb2222", content_key="cccc3333dddd4444",
              urls=("http://scp-wiki.wikidot.com/scp-173",))
CRAWLER = "1.15.4"


def test_object_key_is_keyed_on_identity_not_validity():
    """A re-crawled chunk must replace its predecessor, not pile up versions."""
    moved = Chunk(CHUNK.chunk_id, "a-different-content-key", CHUNK.urls)
    assert object_key("en", CHUNK) == object_key("en", moved)
    assert object_key("en", CHUNK) == "chunks/en/aaaa1111bbbb2222.tar.gz"


def test_sites_do_not_collide():
    assert object_key("en", CHUNK) != object_key("fr", CHUNK)


def test_revision_change_invalidates_the_cache():
    """content_key carries the pages' revisions, so a bump must miss."""
    edited = Chunk(CHUNK.chunk_id, "eeee5555ffff6666", CHUNK.urls)
    assert cache_key(edited, CRAWLER) != cache_key(CHUNK, CRAWLER)


def test_crawler_upgrade_invalidates_the_cache():
    assert cache_key(CHUNK, "1.15.4") != cache_key(CHUNK, "1.16.0")


def test_cache_key_is_stable_for_unchanged_inputs():
    assert cache_key(CHUNK, CRAWLER) == cache_key(CHUNK, CRAWLER)


def test_partial_capture_must_not_satisfy_the_cache():
    """Completeness has to be part of the reuse key.

    Membership and page revisions are both unchanged when a page merely outran its
    load budget, so without this a partially captured chunk would be reused by
    every later run and the loss would become permanent.
    """
    assert cache_key(CHUNK, CRAWLER, complete=True) != cache_key(
        CHUNK, CRAWLER, complete=False
    )


def test_complete_is_the_default_so_callers_cannot_reuse_a_partial_by_accident():
    assert cache_key(CHUNK, CRAWLER) == cache_key(CHUNK, CRAWLER, complete=True)
