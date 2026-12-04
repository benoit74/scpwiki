"""The two ZIM checks that need project knowledge `zimcheck` cannot have.

**`zimcheck` owns dangling links.** It has `-U/--url_internal`, does its own
normalisation, is maintained, and on the 1,000-page ZIM it found the same classes
this module did -- the Apple touch icons and the blocked ad references that are
81% of them. An earlier version of this module reimplemented that check and got
it wrong five separate ways, inventing 83% of the dangling links it reported
(28,767 against 4,853 real). That code is gone; run `zimcheck -A` instead, from
the containerised `ghcr.io/openzim/zim-tools` so the reader is not older than the
libzim that wrote the file.

What is left are two questions `zimcheck` cannot answer, because both depend on
what we *intended* to archive rather than on the ZIM alone:

1. **Did an offset chain come out complete?** For each page we seeded, are its
   `/offset/1..N` all present with no gap? This is the defect that defeated every
   previous SCP attempt (openzim/zim-requests#402), and it needs the seed list.
2. **Does an absolute link point at a host we meant to archive?** `zimcheck`'s
   `--url_external` flags absolute URLs but cannot know which hosts were in
   scope, so it cannot tell a legitimate outbound citation from a page that
   escaped the crawl.
"""

import argparse
import collections
import json
import urllib.error
import urllib.request
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag, urlsplit

# Attributes that carry a URL we care about for reader-visible navigation.
URL_ATTRS = {"href", "src"}
# warc2zim stores an entry at "-/<host>/<path>" inside the content namespace, so
# the host is the *second* path segment, not the first. Forgetting this silently
# broke the chain checker's host filter and mislabelled every dangling target.
NAMESPACE_PREFIX = "-/"
IGNORED_SCHEMES = ("mailto:", "javascript:", "data:", "tel:", "blob:", "#", "about:")


def strip_namespace(path: str) -> str:
    return path[len(NAMESPACE_PREFIX):] if path.startswith(NAMESPACE_PREFIX) else path


def zim_path_for(host: str, path: str, query: str = "") -> str:
    """The ZIM path warc2zim would store `host` + `path` + `query` at.

    The query is part of the path, not an afterthought: warc2zim stores
    `scp-255?theme_url=...` as a distinct entry from `scp-255`. Omitting it made
    this check claim a target was "present in the ZIM" when the entry it found was
    a different page -- the same mistake that produced 2,611 phantom dangling
    links before the dangling check was removed in favour of `zimcheck`.
    """
    suffix = f"?{query}" if query else ""
    return decode_path(f"{NAMESPACE_PREFIX}{host}{path or '/'}{suffix}")


def decode_path(path: str) -> str:
    """Percent-decode a ZIM path so the two spellings of one entry compare equal.

    Wikidot namespaces pages with a colon, and a link to `component:theme` is
    often written `component%3Atheme`. kiwix-serve decodes before lookup, so both
    resolve to the same entry -- verified: `component:theme/1` and
    `component%3Atheme/1` both return HTTP 200 from the same ZIM.

    Comparing raw strings therefore invented dangling links. It accounted for the
    bulk of the 28,767 reported on the 1,000-page ZIM, which was briefly mistaken
    for the most valuable fix outstanding.
    """
    return unquote(path)


class LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in URL_ATTRS and value:
                self.links.append((tag, value.strip()))
            elif name == "srcset" and value:
                for candidate in value.split(","):
                    url = candidate.strip().split(" ")[0]
                    if url:
                        self.links.append((tag, url))


@dataclass
class Report:
    """Findings, split by whether the target is actually in this ZIM.

    A ZIM of a page *subset* legitimately links to pages it does not contain, so a
    raw "absolute link to an in-scope host" count says nothing on its own. Only two
    of these three buckets are defects.
    """

    entries: int = 0
    html_entries: int = 0
    links_checked: int = 0
    # Target entry exists, yet the link still points outward: always a bug.
    escaped_present: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    # Target is on an alias host and the same path exists under the canonical
    # host: the R4 alias-host bug.
    escaped_alias: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    # Target genuinely absent: expected for a subset, a defect for a full branch -
    # so examples are kept, not just counts, but capped per host since on a full
    # branch this bucket can be enormous.
    escaped_absent: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    escaped_absent_counts: collections.Counter = field(default_factory=collections.Counter)
    absent_example_cap: int = 2000
    outbound: collections.Counter = field(default_factory=collections.Counter)

    @property
    def defects(self) -> int:
        return sum(len(v) for v in self.escaped_present.values()) + sum(
            len(v) for v in self.escaped_alias.values()
        )



# urljoin only performs relative resolution for schemes it knows, so a custom
# "zim://" base silently returns the link untouched and every relative link looks
# unresolvable. Borrow http's semantics with a sentinel host instead.


def scan(zim_path: Path, in_scope: list[str], canonical: str | None = None) -> Report:
    from libzim.reader import Archive  # imported late: optional at module import

    archive = Archive(str(zim_path))
    report = Report()

    # The set of paths that actually exist, so relative links can be checked.
    known: set[str] = set()
    html_paths: list[str] = []
    for index in range(archive.all_entry_count):
        entry = archive.get_entry_by_id(index)
        known.add(decode_path(entry.path))
        report.entries += 1
        if entry.is_redirect:
            continue
        mimetype = entry.get_item().mimetype
        if "html" in mimetype:
            html_paths.append(entry.path)

    report.html_entries = len(html_paths)
    scoped = tuple(host.lower() for host in in_scope)

    for path in html_paths:
        entry = archive.get_entry_by_path(path)
        body = bytes(entry.get_item().content).decode("utf-8", errors="replace")
        parser = LinkExtractor()
        try:
            parser.feed(body)
        except Exception:  # noqa: BLE001 - malformed markup must not abort the scan
            continue
        for _tag, raw in parser.links:
            link = urldefrag(raw)[0].strip()
            if not link or link.lower().startswith(IGNORED_SCHEMES):
                continue
            report.links_checked += 1
            split = urlsplit(link)
            if split.scheme in ("http", "https"):
                # `hostname` drops the port and lowercases; comparing raw netloc
                # would file "scp-wiki.wikidot.com:443" as a foreign host and miss
                # the very links we are hunting for.
                host = split.hostname or ""
                # Exact hosts only. A suffix match looked convenient but
                # "scp-wiki.net" then also matched ko.scp-wiki.net and
                # ja.scp-wiki.net -- the Korean and Japanese branches, which are
                # separate ZIMs -- and reported their links as defects. The alias
                # list is short and known (see profile.Profile.alias_hosts), so
                # there is nothing to gain from fuzzy host matching here.
                if host not in scoped:
                    report.outbound[host] += 1
                    continue
                where = f"{path} -> {link}"
                if zim_path_for(host, split.path, split.query) in known:
                    report.escaped_present[host].append(where)
                elif canonical and zim_path_for(
                    canonical, split.path, split.query
                ) in known:
                    report.escaped_alias[host].append(where)
                else:
                    report.escaped_absent_counts[host] += 1
                    if len(report.escaped_absent[host]) < report.absent_example_cap:
                        report.escaped_absent[host].append(where)
                continue
            # A relative link is zimcheck's business: it has --url_internal, does
            # its own normalisation, and does not get it wrong.
    return report


def check_offset_chains(
    zim_path: Path, hosts: list[str], seeded: set[str] | None = None
) -> dict[str, list[int]]:
    """Group every `/offset/N` entry in the ZIM by the page it belongs to.

    A gap in a *seeded* page's offsets means the chain was truncated - the R2
    failure mode (docs/design.md §3 R2).

    `seeded` is required to tell truncation from a page we never asked for. An
    unseeded page's offset can still be captured because the include regex allows
    any `/offset/N` URL, so its chain legitimately starts part-way through:
    scp-6789 showed up as `[4]` with no base page, which is not a defect. Without
    this filter every such page is a false positive.
    """
    from libzim.reader import Archive

    archive = Archive(str(zim_path))
    chains: dict[str, list[int]] = collections.defaultdict(list)
    pattern = re.compile(r"^(?P<base>.+)/offset/(?P<n>\d+)/?$")
    for index in range(archive.all_entry_count):
        entry = archive.get_entry_by_id(index)
        bare = strip_namespace(entry.path)
        match = pattern.match(bare)
        if match and any(bare.startswith(h) for h in hosts):
            chains[match.group("base")].append(int(match.group("n")))
    if seeded is not None:
        chains = collections.defaultdict(
            list,
            {
                base: ns
                for base, ns in chains.items()
                if base.split("/", 1)[-1] in seeded
            },
        )
    return {base: sorted(ns) for base, ns in chains.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zim", type=Path)
    parser.add_argument(
        "--in-scope",
        action="append",
        default=[],
        help="host we intended to archive; absolute links to it are failures "
        "(repeatable)",
    )
    parser.add_argument("--json", type=Path, help="write the full report here")
    parser.add_argument(
        "--max-examples", type=int, default=5, help="examples printed per host"
    )
    parser.add_argument(
        "--canonical",
        help="canonical host; alias-host links whose path exists under it are "
        "reported as the R4 defect rather than as missing pages",
    )
    parser.add_argument(
        "--seeded-slugs",
        type=Path,
        help="file of seeded page slugs, one per line; required for --check-chains "
        "so an unseeded page's partial chain is not reported as a gap",
    )
    parser.add_argument(
        "--check-chains",
        action="store_true",
        help="also report /offset/N chain gaps",
    )
    args = parser.parse_args(argv)

    report = scan(args.zim, args.in_scope, args.canonical)
    print(f"{args.zim.name}: {report.entries} entries, {report.html_entries} HTML, "
          f"{report.links_checked} links checked")
    print(f"  DEFECTS: {report.defects}")
    print(f"    target present in ZIM yet link points out: "
          f"{sum(len(v) for v in report.escaped_present.values())}")
    print(f"    alias host, same path present canonically:  "
          f"{sum(len(v) for v in report.escaped_alias.values())}")
    absent = sum(report.escaped_absent_counts.values())
    print(f"  links to in-scope pages absent from this ZIM: {absent} "
          f"(expected for a page subset, a defect for a full branch)")

    for label, group in (
        ("DEFECT present", report.escaped_present),
        ("DEFECT alias", report.escaped_alias),
    ):
        for host, examples in sorted(group.items(), key=lambda kv: -len(kv[1])):
            print(f"\n  {label} {host}: {len(examples)}")
            for example in examples[: args.max_examples]:
                print(f"    {example}")
            if len(examples) > args.max_examples:
                print(f"    … and {len(examples) - args.max_examples} more")

    if report.escaped_absent_counts:
        top = ", ".join(
            f"{h}:{n}" for h, n in report.escaped_absent_counts.most_common(5)
        )
        print(f"\n  absent targets by host: {top}")
    if report.outbound:
        top = ", ".join(f"{h}:{n}" for h, n in report.outbound.most_common(5))
        print(f"  outbound to out-of-scope hosts (expected): "
              f"{sum(report.outbound.values())} ({top})")

    if args.check_chains:
        seeded = None
        if args.seeded_slugs:
            seeded = {
                line.strip()
                for line in args.seeded_slugs.read_text().splitlines()
                if line.strip()
            }
        else:
            print("\n  note: no --seeded-slugs given, so an unseeded page's partial "
                  "chain may show as a gap")
        chains = check_offset_chains(args.zim, args.in_scope or [""], seeded)
        gapped = {
            base: ns for base, ns in chains.items()
            if ns and ns != list(range(1, len(ns) + 1))
        }
        print(f"\n  offset chains found: {len(chains)}; with gaps: {len(gapped)}")
        for base, ns in list(gapped.items())[: args.max_examples]:
            print(f"    GAP {base}: {ns}")

    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "entries": report.entries,
                    "html_entries": report.html_entries,
                    "links_checked": report.links_checked,
                    "escaped_present": dict(report.escaped_present),
                    "escaped_alias": dict(report.escaped_alias),
                    "escaped_absent": dict(report.escaped_absent),
                    "escaped_absent_counts": dict(report.escaped_absent_counts),
                    "outbound": dict(report.outbound),
                },
                indent=1,
            )
        )
        print(f"\nwrote {args.json}")

    print("\n  run `zimcheck -A` for dangling links, redundancy and integrity: "
          "it owns those checks and this tool deliberately does not")
    return 1 if report.defects else 0


if __name__ == "__main__":
    sys.exit(main())
