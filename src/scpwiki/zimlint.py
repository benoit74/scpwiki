"""Link-integrity scan of a built ZIM.

This exists because every previous SCP attempt was reviewed by clicking around,
which is how "the main meat still links out to the internet" survived several
rounds of review (docs/design.md §7.1). The defect is mechanical, so the check
should be too.

`warc2zim` rewrites a captured link into a relative path inside the ZIM. A link it
could not rewrite stays absolute. So in a finished ZIM:

* an **absolute** http(s) link whose host is one we meant to archive is a page that
  escaped the crawl - the SCP-4558 failure mode;
* a **relative** link resolving to a path with no entry is a dangling internal
  link - captured HTML referring to something that never made it in.

Links to hosts we never intended to archive are reported separately and are not
failures: an article citing wikipedia.org is supposed to point outward.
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
from posixpath import normpath
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit

# Attributes that carry a URL we care about for reader-visible navigation.
URL_ATTRS = {"href", "src"}
# warc2zim stores an entry at "-/<host>/<path>" inside the content namespace, so
# the host is the *second* path segment, not the first. Forgetting this silently
# broke the chain checker's host filter and mislabelled every dangling target.
NAMESPACE_PREFIX = "-/"
IGNORED_SCHEMES = ("mailto:", "javascript:", "data:", "tel:", "blob:", "#", "about:")


def strip_namespace(path: str) -> str:
    return path[len(NAMESPACE_PREFIX):] if path.startswith(NAMESPACE_PREFIX) else path


def zim_path_for(host: str, path: str) -> str:
    """The ZIM path warc2zim would store `host` + `path` at."""
    return decode_path(f"{NAMESPACE_PREFIX}{host}{path or '/'}")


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
    dangling: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    outbound: collections.Counter = field(default_factory=collections.Counter)

    @property
    def defects(self) -> int:
        return sum(len(v) for v in self.escaped_present.values()) + sum(
            len(v) for v in self.escaped_alias.values()
        )

    @property
    def dangling_count(self) -> int:
        return sum(len(v) for v in self.dangling.values())


# urljoin only performs relative resolution for schemes it knows, so a custom
# "zim://" base silently returns the link untouched and every relative link looks
# unresolvable. Borrow http's semantics with a sentinel host instead.
_RESOLVE_HOST = "zim.invalid"


def _resolve(source_path: str, link: str) -> str | None:
    """Resolve a ZIM-relative link against the entry that contains it.

    Returns None when the link leaves the archive (absolute or protocol-relative),
    which the caller handles separately.

    The ordering here is load-bearing, and each step was learned from a false
    positive this function produced:

    1. `urljoin` already resolves `../`, so `normpath` is only a safety net.
    2. Decode **before** normalising. Wikidot namespaces pages with a colon and
       warc2zim stores a query as part of the path, so a link often arrives with
       `%3F`, `%26` and `%3A` encoded into what `urlsplit` sees as the path.
    3. `normpath` must only ever see the path *before* the query. A theme URL
       inside a query contains `//`, and collapsing it to `/` silently
       mismatched 2,596 links whose targets were present all along.
    4. A trailing slash is meaningful: a home page is stored at `<host>/` while
       articles are stored at `<host>/<page>`.
    """
    # Decode *before* joining. urljoin applies RFC 3986 path normalisation, which
    # removes empty segments -- so while the query is still percent-encoded into
    # the path, it collapses the `//` inside an embedded `https://` theme URL.
    # Decoding first makes the `?` a real delimiter, so urljoin treats the rest as
    # a query and leaves it alone.
    joined = urljoin(
        f"http://{_RESOLVE_HOST}/{unquote(source_path)}", unquote(link)
    )
    split = urlsplit(joined)
    if split.hostname != _RESOLVE_HOST:
        return None

    raw = split.path.lstrip("/")
    normalised = normpath(raw) if raw else raw
    if raw.endswith("/") and not normalised.endswith("/"):
        normalised += "/"
    return f"{normalised}?{split.query}" if split.query else normalised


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
                if zim_path_for(host, split.path) in known:
                    report.escaped_present[host].append(where)
                elif canonical and zim_path_for(canonical, split.path) in known:
                    report.escaped_alias[host].append(where)
                else:
                    report.escaped_absent_counts[host] += 1
                    if len(report.escaped_absent[host]) < report.absent_example_cap:
                        report.escaped_absent[host].append(where)
                continue
            if split.scheme:
                continue
            resolved = _resolve(path, link)
            if resolved is not None:
                resolved = decode_path(resolved)
            if resolved is not None and resolved not in known:
                group = strip_namespace(resolved).split("/")[0] or "(root)"
                report.dangling[group].append(f"{path} -> {link}")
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


def verify_against_server(
    findings: dict[str, list[str]], base_url: str, timeout: float = 10.0
) -> tuple[dict[str, list[str]], int]:
    """Keep only findings the live server also cannot serve.

    This function exists because the resolver above was wrong five times -- no
    percent-decoding, a stripped trailing slash, a dropped query, `normpath`
    collapsing `//` inside an embedded URL, and `urljoin` doing the same before
    decoding. Together those invented 83% of the dangling links reported on the
    1,000-page ZIM, every one of them found only by asking kiwix-serve.

    So rather than trust the resolution, confirm each candidate against the thing
    that actually serves the ZIM. Targets are deduplicated first, because a
    handful of them account for thousands of references.
    """
    verdicts: dict[str, bool] = {}
    kept: dict[str, list[str]] = collections.defaultdict(list)
    confirmed = 0
    for group, entries in findings.items():
        for entry in entries:
            target = entry.split(" -> ")[-1].strip()
            resolved = entry.split(" -> ")[0].strip()
            key = f"{resolved}|{target}"
            path = _resolve(resolved, target)
            if path is None:
                continue
            if path not in verdicts:
                url = f"{base_url.rstrip('/')}/{quote(path, safe='/?&=:+,$;@')}"
                try:
                    with urllib.request.urlopen(url, timeout=timeout) as response:
                        verdicts[path] = response.status != 200  # noqa: PLR2004
                except urllib.error.HTTPError as exc:
                    verdicts[path] = exc.code != 200  # noqa: PLR2004
                except Exception:  # noqa: BLE001 - a probe failure is not a verdict
                    verdicts[path] = False
            if verdicts[path]:
                kept[group].append(entry)
                confirmed += 1
    return dict(kept), confirmed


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
        "--verify-with",
        help="base URL of a kiwix-serve serving this ZIM, e.g. "
        "http://localhost:8080/content/<book>. Every candidate finding is then "
        "confirmed against the server, which is authoritative where this tool's "
        "URL resolution has repeatedly not been",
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
    print(f"  dangling (relative, no such entry): {report.dangling_count}")
    absent = sum(report.escaped_absent_counts.values())
    print(f"  links to in-scope pages absent from this ZIM: {absent} "
          f"(expected for a page subset, a defect for a full branch)")

    if args.verify_with:
        before = report.dangling_count
        report.dangling, confirmed = verify_against_server(
            report.dangling, args.verify_with
        )
        print(f"  verified against the server: {confirmed} of {before} dangling "
              f"findings confirmed, {before - confirmed} were resolution errors")

    for label, group in (
        ("DEFECT present", report.escaped_present),
        ("DEFECT alias", report.escaped_alias),
        ("DANGLING", report.dangling),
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
                    "dangling": dict(report.dangling),
                    "outbound": dict(report.outbound),
                },
                indent=1,
            )
        )
        print(f"\nwrote {args.json}")

    return 1 if (report.defects or report.dangling_count) else 0


if __name__ == "__main__":
    sys.exit(main())
