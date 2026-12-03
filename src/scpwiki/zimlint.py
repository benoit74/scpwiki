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
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from posixpath import normpath
from urllib.parse import urldefrag, urljoin, urlsplit

# Attributes that carry a URL we care about for reader-visible navigation.
URL_ATTRS = {"href", "src"}
IGNORED_SCHEMES = ("mailto:", "javascript:", "data:", "tel:", "blob:", "#", "about:")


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
    entries: int = 0
    html_entries: int = 0
    links_checked: int = 0
    escaped: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    dangling: dict[str, list[str]] = field(default_factory=lambda: collections.defaultdict(list))
    outbound: collections.Counter = field(default_factory=collections.Counter)

    @property
    def escaped_count(self) -> int:
        return sum(len(v) for v in self.escaped.values())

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
    """
    joined = urljoin(f"http://{_RESOLVE_HOST}/{source_path}", link)
    split = urlsplit(joined)
    if split.hostname != _RESOLVE_HOST:
        return None
    return normpath(split.path.lstrip("/"))


def scan(zim_path: Path, in_scope: list[str]) -> Report:
    from libzim.reader import Archive  # imported late: optional at module import

    archive = Archive(str(zim_path))
    report = Report()

    # The set of paths that actually exist, so relative links can be checked.
    known: set[str] = set()
    html_paths: list[str] = []
    for index in range(archive.all_entry_count):
        entry = archive.get_entry_by_id(index)
        known.add(entry.path)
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
                if any(host == s or host.endswith("." + s) for s in scoped):
                    # In-scope yet still absolute: it escaped the archive.
                    report.escaped[host].append(f"{path} -> {link}")
                else:
                    report.outbound[host] += 1
                continue
            if split.scheme:
                continue
            resolved = _resolve(path, link)
            if resolved is not None and resolved not in known:
                report.dangling[resolved.split("/")[0]].append(f"{path} -> {link}")
    return report


def check_offset_chains(zim_path: Path, hosts: list[str]) -> dict[str, list[int]]:
    """Group every `/offset/N` entry in the ZIM by the page it belongs to.

    A gap in a page's offsets means the chain was truncated - the R2 failure mode
    (docs/design.md §3 R2).
    """
    from libzim.reader import Archive

    archive = Archive(str(zim_path))
    chains: dict[str, list[int]] = collections.defaultdict(list)
    pattern = re.compile(r"^(?P<base>.+)/offset/(?P<n>\d+)$")
    for index in range(archive.all_entry_count):
        entry = archive.get_entry_by_id(index)
        match = pattern.match(entry.path)
        if match and any(entry.path.startswith(h) for h in hosts):
            chains[match.group("base")].append(int(match.group("n")))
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
        "--check-chains",
        action="store_true",
        help="also report /offset/N chain gaps",
    )
    args = parser.parse_args(argv)

    report = scan(args.zim, args.in_scope)
    print(f"{args.zim.name}: {report.entries} entries, {report.html_entries} HTML, "
          f"{report.links_checked} links checked")
    print(f"  escaped (in-scope but still absolute): {report.escaped_count}")
    print(f"  dangling (relative, no such entry):    {report.dangling_count}")

    for label, group in (("ESCAPED", report.escaped), ("DANGLING", report.dangling)):
        for host, examples in sorted(group.items(), key=lambda kv: -len(kv[1])):
            print(f"\n  {label} {host}: {len(examples)}")
            for example in examples[: args.max_examples]:
                print(f"    {example}")
            if len(examples) > args.max_examples:
                print(f"    … and {len(examples) - args.max_examples} more")

    if report.outbound:
        top = ", ".join(f"{h}:{n}" for h, n in report.outbound.most_common(5))
        print(f"\n  outbound to out-of-scope hosts (expected): {sum(report.outbound.values())} ({top})")

    if args.check_chains:
        chains = check_offset_chains(args.zim, args.in_scope or [""])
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
                    "escaped": dict(report.escaped),
                    "dangling": dict(report.dangling),
                    "outbound": dict(report.outbound),
                },
                indent=1,
            )
        )
        print(f"\nwrote {args.json}")

    return 1 if (report.escaped_count or report.dangling_count) else 0


if __name__ == "__main__":
    sys.exit(main())
