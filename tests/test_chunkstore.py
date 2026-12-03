"""Tests for the chunk store's keying, which decides cache hits and misses.

The S3 round trip itself needs real credentials and is a Phase 2 exit criterion;
these cover the pure logic that decides whether a stored chunk is reused.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from scpwiki.chunk import Chunk  # noqa: E402
from scpwiki.chunkstore import cache_key, object_key  # noqa: E402

CHUNK = Chunk(chunk_id="aaaa1111bbbb2222", content_key="cccc3333dddd4444",
              urls=("http://scp-wiki.wikidot.com/scp-173",))
CRAWLER = "1.15.4"


def test_object_key_separates_chunk_identity_from_capture_state():
    """Identity lives in the path; state is a separate path segment.

    The state has to be in the key rather than only in metadata because the
    bucket has object lock enabled: overwriting a key is refused, so a repaired
    chunk must land as a *new* object rather than replacing the partial one.
    """
    complete = cache_key(CHUNK, CRAWLER, complete=True)
    partial = cache_key(CHUNK, CRAWLER, complete=False)

    assert object_key("scp-wiki_en_all", CHUNK, complete) == (
        f"chunk-cache/scp-wiki_en_all/{CHUNK.chunk_id}/{complete}.tar.gz"
    )
    # Same chunk, different capture state -> different immutable objects.
    assert object_key("scp-wiki_en_all", CHUNK, complete) != object_key(
        "scp-wiki_en_all", CHUNK, partial
    )
    # Identity still groups them, so retention can target one chunk's prefix.
    for state in (complete, partial):
        assert f"/{CHUNK.chunk_id}/" in object_key("scp-wiki_en_all", CHUNK, state)


def test_sites_do_not_collide():
    assert object_key("scp-wiki_en_all", CHUNK, "st") != object_key("scp-wiki_fr_all", CHUNK, "st")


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


def test_redact_blanks_credentials_so_errors_are_safe_to_log():
    from scpwiki.chunkstore import redact

    url = (
        "https://s3.us-west-1.wasabisys.com/"
        "?keyId=AKIAEXAMPLE1234567&secretAccessKey=sup3rs3cret&bucketName=org-kiwix-zimit"
    )
    safe = redact(f"failed to connect to {url}")
    assert "sup3rs3cret" not in safe
    assert "AKIAEXAMPLE1234567" not in safe
    # The non-secret parts stay, so the message is still diagnosable.
    assert "bucketName=org-kiwix-zimit" in safe
    assert "s3.us-west-1.wasabisys.com" in safe


def test_read_s3_url_prefers_a_file_and_rejects_an_empty_one(tmp_path, monkeypatch):
    from scpwiki.chunkstore import S3_URL_ENV, read_s3_url

    monkeypatch.setenv(S3_URL_ENV, "https://env.example/?secretAccessKey=fromenv")
    path = tmp_path / "s3-url"
    path.write_text("https://file.example/?secretAccessKey=fromfile\n")
    assert read_s3_url(path).endswith("fromfile")
    assert read_s3_url(None).endswith("fromenv")

    empty = tmp_path / "empty"
    empty.write_text("  \n")
    with pytest.raises(ValueError):
        read_s3_url(empty)

    monkeypatch.delenv(S3_URL_ENV)
    with pytest.raises(ValueError):
        read_s3_url(None)


def test_repr_does_not_leak_the_url():
    from scpwiki.chunkstore import ChunkStore

    store = ChunkStore.__new__(ChunkStore)
    object.__setattr__(store, "url", "https://x/?secretAccessKey=nope")
    object.__setattr__(store, "zim_name", "scp-wiki_en_all")
    object.__setattr__(store, "crawler_version", "1.15.4")
    assert "nope" not in repr(store)


def test_key_namespace_rejects_values_that_would_escape_the_prefix():
    """The bucket is shared across every run, so the namespace must be tight."""
    from scpwiki.chunkstore import object_key

    for bad in ("../other", "a/b", "", ".hidden", "with space"):
        with pytest.raises(ValueError):
            object_key(bad, CHUNK, "st")


def test_manifest_shares_the_chunk_namespace():
    from scpwiki.chunkstore import manifest_key

    assert manifest_key("scp-wiki_en_all") == (
        "chunk-cache/scp-wiki_en_all/manifest.json"
    )
