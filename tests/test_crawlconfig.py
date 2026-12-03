"""Crawl config invariants, including what separates a repair pass from a crawl."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scpwiki.crawlconfig import build_config  # noqa: E402
from scpwiki.profile import EN  # noqa: E402

SEEDS = ["https://scp-wiki.wikidot.com/target-audience/offset/14"]


def test_main_pass_follows_offset_chains():
    config = build_config(EN, SEEDS, "c")
    assert config["depth"] == 100
    assert config["include"] == [EN.offset_include()]


def test_repair_pass_fetches_exactly_what_it_is_given():
    """Link following on a repair re-walks the chain of whatever it repairs.

    Seeding a single `/offset/14` produced a 14-page crawl, because the pager
    links its neighbours and the include regex admits them -- yet those were
    already captured by the main pass. A partial page's problem is its
    subresources, not chain discovery.
    """
    config = build_config(EN, SEEDS, "c", patient=True)
    assert config["depth"] == 0
    assert config["include"] == []
    assert config["extraHops"] == 0


def test_repair_differs_by_scope_not_by_waiting_longer():
    """What makes a repair work is isolation, not patience.

    The same page took 321s and failed on one attempt, then 8.6s and succeeded
    on the next, with identical settings. So the repair pass no longer buys a
    bigger timeout; it buys the page the whole browser and a scope of exactly
    itself.
    """
    main = build_config(EN, SEEDS, "c")
    repair = build_config(EN, SEEDS, "c", patient=True)

    assert repair["pageLoadTimeout"] == main["pageLoadTimeout"]
    assert repair["behaviorTimeout"] == main["behaviorTimeout"]
    # The real differences:
    assert repair["depth"] == 0 and main["depth"] == 100
    assert repair["include"] == [] and main["include"] != []
    # netIdleWait is raised a little, which is bounded by the page going quiet
    # rather than being a flat cost.
    assert repair["netIdleWait"] > 2
    # And a flat per-page wait is absent from both.
    assert "postLoadDelay" not in main
    assert "postLoadDelay" not in repair


def test_ads_are_blocked_on_both_passes():
    for patient in (False, True):
        config = build_config(EN, SEEDS, "c", patient=patient)
        assert config["blockAds"] is True
        assert config["blockRules"] == EN.block_rules()


def test_timeouts_are_sized_from_measured_loads_not_guessed():
    """Every successful repair-pass load landed inside 8.6s; the 321s outlier
    failed anyway and its retry took 8.6s. So the budget is modest and the
    retries do the work."""
    main = build_config(EN, SEEDS, "c")
    repair = build_config(EN, SEEDS, "c", patient=True)
    for config in (main, repair):
        assert config["pageLoadTimeout"] == 60, "7x the slowest observed success"
        # Not below the crawler's own 90s default: under-setting this is itself a
        # way to provoke "skipping behaviors for slow page".
        assert config["behaviorTimeout"] >= 90
