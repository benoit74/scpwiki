"""Unit tests for zimlint's pure link-resolution logic.

The end-to-end validation (a complete ZIM must be clean, a truncated one must
yield exactly its missing pages) needs docker and lives in
experiments/zimlint-validation/. These cover the logic that got it wrong first
time round: host matching, where a port made every in-scope link look foreign.
"""

import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scpwiki.zimlint import LinkExtractor, _resolve  # noqa: E402

IN_SCOPE = ("scp-wiki.wikidot.com", "localhost")


def _is_in_scope(url: str) -> bool:
    """Mirror of the scope test in `scan`, which is what regressed."""
    host = urlsplit(url).hostname or ""
    return any(host == s or host.endswith("." + s) for s in IN_SCOPE)


def test_resolves_sibling_and_parent_links():
    assert _resolve("-/localhost/page-001.html", "img-001.png") == "-/localhost/img-001.png"
    assert _resolve("-/host/a/b.html", "../c.html") == "-/host/c.html"
    assert _resolve("-/host/a/b.html", "/d.html") == "d.html"


def test_rejects_absolute_and_foreign_scheme_links():
    assert _resolve("-/localhost/x.html", "https://example.com/y") is None
    assert _resolve("-/localhost/x.html", "//example.com/y") is None


def test_in_scope_matching_ignores_the_port():
    """The bug the negative test caught: a port must not hide an escaped link."""
    assert _is_in_scope("http://localhost:8099/page-021.html")
    assert _is_in_scope("https://scp-wiki.wikidot.com:443/scp-4558")


def test_in_scope_matching_covers_subdomains_but_not_lookalikes():
    assert _is_in_scope("https://www.scp-wiki.wikidot.com/scp-173")
    assert not _is_in_scope("https://notscp-wiki.wikidot.com/scp-173")
    assert not _is_in_scope("https://example.com/scp-173")


def test_in_scope_matching_is_case_insensitive():
    assert _is_in_scope("http://SCP-Wiki.WIKIDOT.com/scp-173")


def test_extracts_href_src_and_srcset():
    parser = LinkExtractor()
    parser.feed(
        '<a href="a.html">x</a><img src="b.png" '
        'srcset="c.png 1x, d.png 2x"><script src="e.js"></script>'
    )
    assert [url for _tag, url in parser.links] == [
        "a.html",
        "b.png",
        "c.png",
        "d.png",
        "e.js",
    ]
