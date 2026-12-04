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
    config = build_config(EN, SEEDS, "c", repair=True)
    assert config["depth"] == 0
    assert config["include"] == []
    assert config["extraHops"] == 0


def test_repair_differs_by_scope_only():
    """What makes a repair work is isolation, not patience.

    The same page took 321s and failed on one attempt, then 8.6s and succeeded on
    the next with identical settings. So the repair pass buys the page the whole
    browser and a scope of exactly itself, and nothing else.
    """
    main = build_config(EN, SEEDS, "c")
    repair = build_config(EN, SEEDS, "c", repair=True)

    assert repair["depth"] == 0 and main["depth"] == 100
    assert repair["include"] == [] and main["include"] != []


def test_no_timeout_is_ever_overridden():
    """Every timeout stays at the crawler's own default, deliberately.

    The failing loads were stalls, not slow pages, so no value is the right
    answer; the stall sits between crawler and browser where we cannot see it,
    and retrying is what clears it. Overriding these is tuning against noise --
    and setting behaviorTimeout *below* its default is itself a way to provoke
    "skipping behaviors for slow page".
    """
    tunables = (
        "pageLoadTimeout", "behaviorTimeout", "netIdleWait",
        "postLoadDelay", "pageExtraDelay",
    )
    for kwargs in ({}, {"repair": True}):
        config = build_config(EN, SEEDS, "c", **kwargs)
        assert not [k for k in tunables if k in config]


def test_ads_are_blocked_on_both_passes():
    for repair in (False, True):
        config = build_config(EN, SEEDS, "c", repair=repair)
        assert config["blockAds"] is True
        assert config["blockRules"] == EN.block_rules()


def test_include_regex_is_restricted_to_the_chunks_own_seeds():
    """Following any page's offsets pulled in chains nobody asked for.

    59 of 78 offset chains in the 1,000-page Phase 3 ZIM had no base page, one
    starting at offset 4, because the regex admitted any `/offset/N`. Restricting
    it to the chunk's own slugs also makes a chunk's work bounded by its seed
    list.
    """
    import re

    config = build_config(
        EN,
        [EN.seed_url("scp-2998"), EN.seed_url("scp-4558")],
        "c",
        seed_slugs=["scp-2998", "scp-4558"],
    )
    rx = re.compile(config["include"][0])
    assert rx.match("https://scp-wiki.wikidot.com/scp-2998/offset/1")
    assert rx.match("http://www.scp-wiki.net/scp-4558/offset/5")
    # another page's chain is no longer in scope
    assert not rx.match("https://scp-wiki.wikidot.com/target-audience/offset/14")
    assert not rx.match("https://scp-wiki.wikidot.com/scp-2998/offset/0")
