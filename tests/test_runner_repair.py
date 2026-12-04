"""The repair pass must re-crawl only the pages that were captured partially.

A page that outruns its load budget is still recorded as crawled and the chunk
still exits 0, so the partial capture needs detecting. But retrying the whole
chunk to fix two of twenty pages wastes most of the work, and since the slowness
belongs to the site rather than the page, a full re-crawl would likely surface a
different set of slow pages and never converge.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scpwiki.chunk import Chunk  # noqa: E402
from scpwiki.profile import EN  # noqa: E402

CHUNK = Chunk(
    chunk_id="deadbeefdeadbeef",
    content_key="cafecafecafecafe",
    urls=tuple(f"http://scp-wiki.wikidot.com/scp-{n:04d}" for n in range(1, 21)),
)
SLUGS = {url: url.rsplit("/", 1)[-1] for url in CHUNK.urls}
SLOW = {
    "https://scp-wiki.wikidot.com/scp-0003",
    "https://scp-wiki.wikidot.com/scp-0007",
}


def _record_passes(monkeypatch, outcomes):
    """Replace _run_pass with a scripted stub, recording how it was called."""
    import scpwiki.runner as runner

    calls = []

    def fake(profile, work, image, collection, seeds, *, workers, repair, tag):
        calls.append({"seeds": list(seeds), "workers": workers,
                      "repair": repair, "tag": tag})
        return outcomes[len(calls) - 1]

    monkeypatch.setattr(runner, "_run_pass", fake)
    return calls, runner


def test_repair_seeds_only_the_partial_pages(monkeypatch, tmp_path):
    calls, runner = _record_passes(
        monkeypatch,
        [(0, 100.0, SLOW), (0, 20.0, set())],  # main flags 2, repair fixes both
    )
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS
    )

    assert len(calls) == 2, "expected one main pass and one repair pass"
    assert len(calls[0]["seeds"]) == 20, "main pass crawls the whole chunk"
    # The point of the exercise: the repair crawls 2 pages, not 20.
    assert sorted(calls[1]["seeds"]) == sorted(SLOW)
    assert calls[1]["workers"] == 1, "a slow page should get the whole browser"
    assert calls[1]["repair"] is True
    assert outcome["incomplete_pages"] == []
    assert sorted(outcome["repaired_pages"]) == sorted(SLOW)
    assert outcome["repair_rounds"] == 1
    assert outcome["seconds"] == 120.0


def test_no_repair_pass_when_nothing_was_partial(monkeypatch, tmp_path):
    calls, runner = _record_passes(monkeypatch, [(0, 42.0, set())])
    outcome = runner.crawl_chunk(EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS)
    assert len(calls) == 1
    assert outcome["repair_rounds"] == 0
    assert outcome["incomplete_pages"] == []


def test_repair_narrows_across_rounds_and_gives_up(monkeypatch, tmp_path):
    """A page that stays slow must not loop forever, and must be reported."""
    stubborn = {"https://scp-wiki.wikidot.com/scp-0007"}
    calls, runner = _record_passes(
        monkeypatch,
        [(0, 100.0, SLOW), (0, 30.0, stubborn), (0, 30.0, stubborn)],
    )
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS, repair_rounds=2
    )
    assert len(calls) == 3, "main + 2 repair rounds, then stop"
    # Round 2 retries only what round 1 failed to fix.
    assert sorted(calls[2]["seeds"]) == sorted(stubborn)
    assert outcome["repair_rounds"] == 2
    assert outcome["incomplete_pages"] == sorted(stubborn)
    assert outcome["repaired_pages"] == ["https://scp-wiki.wikidot.com/scp-0003"]


def test_repair_disabled_skips_the_pass(monkeypatch, tmp_path):
    calls, runner = _record_passes(monkeypatch, [(0, 100.0, SLOW)])
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS, repair_rounds=0
    )
    assert len(calls) == 1
    assert outcome["incomplete_pages"] == sorted(SLOW)


def test_resume_of_an_incomplete_chunk_repairs_only_listed_pages(
    monkeypatch, tmp_path
):
    """Resuming must keep the captures that worked.

    Without `repair_only` the main pass runs again and re-crawls all 20 pages to
    fix 2, discarding 18 perfectly good captures for nothing.
    """
    calls, runner = _record_passes(monkeypatch, [(0, 25.0, set())])
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS,
        repair_only=sorted(SLOW),
    )
    assert len(calls) == 1, "no main pass on resume, only the repair"
    assert calls[0]["tag"].startswith("repair")
    assert sorted(calls[0]["seeds"]) == sorted(SLOW)
    assert calls[0]["workers"] == 1
    assert calls[0]["repair"] is True
    assert outcome["incomplete_pages"] == []
    assert sorted(outcome["repaired_pages"]) == sorted(SLOW)


def test_resume_reports_pages_that_stay_partial(monkeypatch, tmp_path):
    stubborn = sorted(SLOW)[:1]
    calls, runner = _record_passes(monkeypatch, [(0, 25.0, set(stubborn))])
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS,
        repair_only=sorted(SLOW), repair_rounds=1,
    )
    assert len(calls) == 1
    assert outcome["incomplete_pages"] == stubborn


def test_restored_partial_chunk_repairs_only_its_recorded_pages(tmp_path):
    """A fresh host has no manifest, so the bundle's own record must be read.

    Otherwise the restore path fetches the partial WARCs and then re-crawls the
    whole chunk anyway.
    """
    import json

    from scpwiki.runner import chunk_archive_dir, read_restored_record

    archive = chunk_archive_dir(tmp_path, CHUNK)
    archive.mkdir(parents=True)
    (archive.parent / "chunk.json").write_text(
        json.dumps({"status": "incomplete", "content_key": CHUNK.content_key,
                    "incomplete_pages": sorted(SLOW)})
    )
    restored = read_restored_record(tmp_path, CHUNK)
    assert restored["incomplete_pages"] == sorted(SLOW)
    assert restored["content_key"] == CHUNK.content_key


def test_read_restored_record_tolerates_a_missing_or_corrupt_bundle(tmp_path):
    from scpwiki.runner import chunk_archive_dir, read_restored_record

    assert read_restored_record(tmp_path, CHUNK) == {}
    archive = chunk_archive_dir(tmp_path, CHUNK)
    archive.mkdir(parents=True)
    (archive.parent / "chunk.json").write_text("{not json")
    assert read_restored_record(tmp_path, CHUNK) == {}


def test_an_incomplete_chunk_is_not_re_crawled_in_full(monkeypatch, tmp_path):
    """Exhausting repair rounds must not fall through to a whole-chunk re-crawl.

    Observed in Phase 3: a chunk reported `incomplete, repaired 7, 2 still
    partial` and the retry loop then started an 89-page main pass, which is how
    one chunk consumed 5,131s. The partial pages are recorded, so a later run
    repairs exactly those.
    """
    stubborn = sorted(SLOW)[:1]
    calls, runner = _record_passes(
        monkeypatch,
        # main flags 2, repair round 1 fixes one, round 2 fixes nothing
        [(0, 100.0, SLOW), (0, 30.0, set(stubborn)), (0, 30.0, set(stubborn))],
    )
    outcome = runner.crawl_chunk(
        EN, CHUNK, tmp_path, "img", workers=2, slugs=SLUGS, repair_rounds=2
    )
    assert outcome["incomplete_pages"] == stubborn
    # main + 2 repair rounds and nothing more: no second main pass.
    assert len(calls) == 3
    assert [c["tag"].startswith("main") for c in calls] == [True, False, False]


def test_a_crawler_error_still_retries(monkeypatch, tmp_path):
    """`failed` is different from `incomplete` and is worth another attempt."""
    calls, runner = _record_passes(monkeypatch, [(1, 5.0, set()), (0, 90.0, set())])
    import scpwiki.runner as runner_mod

    ctx = runner_mod.RunContext(
        profile=EN, args=_args(tmp_path), store=None, slugs=SLUGS,
        manifest={"chunks": {}}, total=1,
    )
    status = runner_mod.process_chunk(ctx, 1, CHUNK)
    assert status == "done"
    assert len(calls) == 2, "a non-zero exit should be retried"


def _args(tmp_path):
    import argparse

    return argparse.Namespace(
        work=tmp_path, image="img", workers=2, retries=2, repair_rounds=2,
        allow_incomplete=False,
    )
