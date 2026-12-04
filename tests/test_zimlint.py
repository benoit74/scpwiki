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


def test_in_scope_matching_rejects_other_branch_subdomains():
    """The bug that invented 4 phantom defects in Phase 2.

    A suffix match on "scp-wiki.net" also catches ko./ja.scp-wiki.net, which are
    the Korean and Japanese branches and get their own ZIMs, so links to them are
    correct outbound links rather than defects.
    """
    scoped = {"scp-wiki.wikidot.com", "scpwiki.com", "www.scp-wiki.net"}

    def in_scope(url: str) -> bool:
        return (urlsplit(url).hostname or "") in scoped

    assert in_scope("http://www.scp-wiki.net/scp-4558/offset/1")
    assert not in_scope("http://ko.scp-wiki.net/")
    assert not in_scope("http://ja.scp-wiki.net/")


def test_chain_check_ignores_pages_that_were_not_seeded(monkeypatch):
    """scp-6789 appeared as chain [4] with no base page: not a truncation.

    The include regex permits any /offset/N URL, so an unseeded page's offset can
    be captured on its own and its chain legitimately starts part-way through.
    """
    import types

    import libzim.reader

    from scpwiki.zimlint import check_offset_chains

    entries = [
        "-/scp-wiki.wikidot.com/scp-2998/offset/1",
        "-/scp-wiki.wikidot.com/scp-2998/offset/2",
        "-/scp-wiki.wikidot.com/scp-6789/offset/4",
    ]

    class FakeArchive:
        all_entry_count = len(entries)

        def __init__(self, _path):
            pass

        def get_entry_by_id(self, index):
            return types.SimpleNamespace(path=entries[index])

    # check_offset_chains imports Archive inside the function, so the module
    # attribute is what has to be replaced.
    monkeypatch.setattr(libzim.reader, "Archive", FakeArchive)

    unfiltered = check_offset_chains(Path("ignored"), ["scp-wiki.wikidot.com"])
    assert "scp-wiki.wikidot.com/scp-6789" in unfiltered

    filtered = check_offset_chains(
        Path("ignored"), ["scp-wiki.wikidot.com"], seeded={"scp-2998"}
    )
    assert set(filtered) == {"scp-wiki.wikidot.com/scp-2998"}


def test_percent_encoded_paths_compare_equal_to_their_decoded_entry():
    """kiwix-serve decodes before lookup, so zimlint must too.

    Wikidot namespaces pages with a colon and links are often written with `%3A`.
    Both `component:theme/1` and `component%3Atheme/1` return HTTP 200 from the
    same ZIM, so comparing raw strings invented dangling links -- most of the
    28,767 reported on the 1,000-page ZIM.
    """
    from scpwiki.zimlint import decode_path

    assert decode_path("-/host/local--code/component%3Atheme/1") == (
        "-/host/local--code/component:theme/1"
    )
    assert decode_path("-/host/a%20b.png") == "-/host/a b.png"
    # already-decoded paths are unchanged, so the comparison is symmetric
    assert decode_path("-/host/component:theme/1") == "-/host/component:theme/1"


def test_resolution_preserves_a_meaningful_trailing_slash():
    """warc2zim stores a home page at "<host>/" but articles at "<host>/<page>".

    So a trailing slash distinguishes two different entries, and normpath
    stripping it turned every `./` link from a home page into a phantom dangling
    link -- 5,047 of them on the 1,000-page ZIM. kiwix-serve answers
    "scp-wiki.wikidot.com/" with 200 and "scp-wiki.wikidot.com" with 404.
    """
    assert _resolve("-/scp-wiki.wikidot.com/", "./") == "-/scp-wiki.wikidot.com/"
    assert _resolve("-/host/a/b.html", "../") == "-/host/"
    # a link to a real page must not gain one
    assert _resolve("-/host/a/b.html", "c.html") == "-/host/a/c.html"
    assert _resolve("-/host/a/b.html", "../c") == "-/host/c"


def test_resolution_keeps_the_query_string():
    """warc2zim stores the query as part of the ZIM path, so it must be kept.

    Dropping it reported every link to a URL with a query as dangling -- 2,596 on
    the 1,000-page ZIM, all `styleFrame.html?...`, whose targets were present all
    along.
    """
    assert _resolve("-/host/page", "other?a=1&b=2") == "-/host/other?a=1&b=2"
    # a theme URL inside the query contains "//", which normpath would collapse,
    # so normpath must only see the path component
    link = "../interwiki.scpwiki.com/styleFrame.html?theme=https://cdn.x/y.css"
    resolved = _resolve("-/scp-wiki.wikidot.com/scp-173", link)
    assert resolved == (
        "-/interwiki.scpwiki.com/styleFrame.html?theme=https://cdn.x/y.css"
    )
    assert "https:/cdn" not in resolved


def test_resolution_survives_a_query_encoded_into_the_path():
    """The fifth false positive this resolver produced.

    warc2zim stores a query as part of the ZIM path, and links arrive with `%3F`,
    `%26` and `%3A` encoded into what urlsplit sees as the path. normpath then
    collapsed the `//` inside an embedded `https://` theme URL, mismatching 2,596
    links whose targets were present all along.
    """
    link = (
        "../interwiki.scpwiki.com/styleFrame.html"
        "%3Fpriority=0%26theme=https%3A//cdn.scpwiki.com/theme/en/x.css"
    )
    resolved = _resolve("-/scp-wiki.wikidot.com/", link)
    assert resolved == (
        "-/interwiki.scpwiki.com/styleFrame.html"
        "?priority=0&theme=https://cdn.scpwiki.com/theme/en/x.css"
    )
    assert "https:/cdn" not in resolved, "the // inside the query was collapsed"
