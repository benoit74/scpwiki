"""The chunker's stability properties, which the S3 cache depends on.

If any of these break, chunks stop being reusable across runs and the bucket
(docs/design.md §2.5) stops being worth having.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scpwiki.chunk import chunk_seeds  # noqa: E402

TARGET = 20


def _rows(count: int, *, revision: int = 3) -> list[dict]:
    return [
        {
            "url": f"http://scp-wiki.wikidot.com/scp-{n:05d}",
            "revision_count": revision,
        }
        for n in range(count)
    ]


def test_chunking_covers_every_seed_exactly_once():
    rows = _rows(500)
    chunks = chunk_seeds(rows, TARGET)
    flat = [url for chunk in chunks for url in chunk.urls]
    assert sorted(flat) == sorted(r["url"] for r in rows)
    assert len(flat) == len(set(flat))


def test_chunking_is_deterministic_across_calls():
    rows = _rows(500)
    assert chunk_seeds(rows, TARGET) == chunk_seeds(rows, TARGET)


def test_chunking_ignores_input_order():
    """Boundaries must come from content, not from enumeration order."""
    rows = _rows(500)
    assert chunk_seeds(rows, TARGET) == chunk_seeds(list(reversed(rows)), TARGET)


def test_inserting_one_page_perturbs_exactly_one_chunk():
    """The property the whole S3 cache rests on (§2.5).

    With positional boundaries this would be ~half the chunks; with
    content-defined boundaries it must be exactly one.
    """
    rows = _rows(500)
    before = {c.chunk_id for c in chunk_seeds(rows, TARGET)}
    extra = {"url": "http://scp-wiki.wikidot.com/scp-00250-new", "revision_count": 1}
    after = {c.chunk_id for c in chunk_seeds([*rows, extra], TARGET)}
    assert len(after - before) == 1
    assert len(before - after) == 1


def test_revision_bump_changes_content_key_but_not_identity():
    """A page edited upstream must invalidate its chunk without moving it."""
    rows = _rows(500)
    before = chunk_seeds(rows, TARGET)
    bumped = [
        {**row, "revision_count": 99} if row["url"].endswith("00250") else row
        for row in rows
    ]
    after = chunk_seeds(bumped, TARGET)

    assert {c.chunk_id for c in after} == {c.chunk_id for c in before}
    stale = {c.content_key for c in after} - {c.content_key for c in before}
    assert len(stale) == 1


def test_chunk_sizes_stay_within_their_bounds():
    chunks = chunk_seeds(_rows(2000), TARGET)
    assert all(c.size <= TARGET * 3 for c in chunks)
    # Only the final chunk may fall below the floor, since it takes the remainder.
    assert all(c.size >= TARGET * 0.25 for c in chunks[:-1])
