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


def test_repair_pass_is_patient_and_the_main_pass_is_not():
    main = build_config(EN, SEEDS, "c")
    repair = build_config(EN, SEEDS, "c", patient=True)
    assert repair["pageLoadTimeout"] > main["pageLoadTimeout"]
    assert repair["behaviorTimeout"] > main["behaviorTimeout"]
    # A flat per-page wait is deliberately absent: at 15s it would add ~106h
    # over 25,513 pages.
    assert "postLoadDelay" not in main
    assert "postLoadDelay" not in repair


def test_ads_are_blocked_on_both_passes():
    for patient in (False, True):
        config = build_config(EN, SEEDS, "c", patient=patient)
        assert config["blockAds"] is True
        assert config["blockRules"] == EN.block_rules()
