"""Stage 5: measure a built ZIM, so each phase's numbers are comparable.

Phase 2's job is calibration (docs/design.md §5), and the figures it needs are
all derivable from the ZIM plus the WARCs that produced it:

* bytes and entries **by host**, which is how scope leakage shows up -- any host
  from §4.4 appearing at all is a regression;
* the per-asset size distribution, which sets the `mini` flavour's cap (§4.3);
* the ad/tracking share, which Phase 1 measured at 21.2% of bytes;
* the WARC-to-ZIM volume ratio, which sizes Phase 4's disk and S3 budget.
"""

import argparse
import collections
import json
import sys
from pathlib import Path

# Hosts that must never appear: ads, trackers, consent managers (§4.4). Matched
# as substrings of the host, which is fine for a report (the crawl-time block
# rules are host-anchored).
AD_MARKERS = (
    "scalibur", "confiant", "geoedge", "nitropay", "nitrocnct", "nit.ro",
    "doubleclick", "inmobi", "adnxs", "amazon-adsystem", "casalemedia",
    "criteo", "pubmatic", "rubiconproject", "btloader", "ad-delivery",
)
# Draft wikis and other-branch hosts that §4.4 also excludes.
JUNK_MARKERS = ("sandbox", "wdfiles.com/local--code/theme")


def percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def analyse(zim_path: Path) -> dict:
    from libzim.reader import Archive

    archive = Archive(str(zim_path))
    entries = collections.Counter()
    size_by_host = collections.Counter()
    size_by_mime = collections.Counter()
    entries_by_mime = collections.Counter()
    asset_sizes: list[int] = []
    total = 0

    for index in range(archive.all_entry_count):
        entry = archive.get_entry_by_id(index)
        path = entry.path[2:] if entry.path.startswith("-/") else entry.path
        host = path.split("/")[0]
        entries[host] += 1
        if entry.is_redirect:
            continue
        item = entry.get_item()
        size = item.size
        total += size
        size_by_host[host] += size
        size_by_mime[item.mimetype] += size
        entries_by_mime[item.mimetype] += 1
        if not item.mimetype.startswith("text/html"):
            asset_sizes.append(size)

    ad_bytes = sum(
        n for host, n in size_by_host.items()
        if any(marker in host for marker in AD_MARKERS)
    )
    junk_bytes = sum(
        n for host, n in size_by_host.items()
        if any(marker in host for marker in JUNK_MARKERS)
    )
    return {
        "zim": zim_path.name,
        "zim_file_bytes": zim_path.stat().st_size,
        "all_entry_count": archive.all_entry_count,
        "article_count": archive.article_count,
        "content_bytes": total,
        "entries_by_host": dict(entries.most_common()),
        "bytes_by_host": dict(size_by_host.most_common()),
        "bytes_by_mime": dict(size_by_mime.most_common()),
        "entries_by_mime": dict(entries_by_mime.most_common()),
        "ad_bytes": ad_bytes,
        "junk_bytes": junk_bytes,
        "asset_size_percentiles": {
            f"p{int(f * 100)}": percentile(asset_sizes, f)
            for f in (0.5, 0.9, 0.95, 0.99, 0.999)
        },
        "asset_max_bytes": max(asset_sizes, default=0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zim", type=Path)
    parser.add_argument("--pages", type=int, help="seed pages, for per-page figures")
    parser.add_argument("--warc-dir", type=Path, help="crawl dir, for the WARC ratio")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--top", type=int, default=12)
    args = parser.parse_args(argv)

    data = analyse(args.zim)
    total = data["content_bytes"]
    print(f"{data['zim']}: {data['all_entry_count']} entries "
          f"({data['article_count']} articles), "
          f"{data['zim_file_bytes'] / 2**20:.1f} MiB on disk, "
          f"{total / 2**20:.1f} MiB of content")

    print(f"\n{'host':46} {'entries':>7} {'bytes':>13} {'share':>6}")
    for host, size in list(data["bytes_by_host"].items())[: args.top]:
        flag = ""
        if any(m in host for m in AD_MARKERS):
            flag = "  <-- AD"
        elif any(m in host for m in JUNK_MARKERS):
            flag = "  <-- JUNK"
        print(f"{host:46} {data['entries_by_host'][host]:7} {size:13,} "
              f"{size / total:5.1%}{flag}")

    print(f"\nad/tracking: {data['ad_bytes']:,} ({data['ad_bytes'] / total:.2%}) "
          f"| other junk: {data['junk_bytes']:,} "
          f"({data['junk_bytes'] / total:.2%})")

    print(f"\n{'mimetype':34} {'entries':>7} {'bytes':>13}")
    for mime, size in list(data["bytes_by_mime"].items())[:8]:
        print(f"{mime:34} {data['entries_by_mime'][mime]:7} {size:13,}")

    pct = data["asset_size_percentiles"]
    print(f"\nnon-HTML asset sizes: " +
          "  ".join(f"{k}={v:,}" for k, v in pct.items()) +
          f"  max={data['asset_max_bytes']:,}")

    if args.pages:
        print(f"\nper seed page ({args.pages} seeds): "
              f"{total / args.pages / 1024:,.0f} KiB content, "
              f"{data['all_entry_count'] / args.pages:.1f} entries")
        print(f"  extrapolated to 25,513 pages: "
              f"{total / args.pages * 25513 / 2**30:,.1f} GiB content, "
              f"{data['all_entry_count'] / args.pages * 25513 / 1000:,.0f}k entries")

    if args.warc_dir and args.warc_dir.exists():
        warc_bytes = sum(
            f.stat().st_size for f in args.warc_dir.rglob("*.warc.gz")
        ) + sum(f.stat().st_size for f in args.warc_dir.rglob("*.warc"))
        data["warc_bytes"] = warc_bytes
        print(f"\nWARC volume: {warc_bytes / 2**20:.1f} MiB "
              f"-> ZIM {data['zim_file_bytes'] / 2**20:.1f} MiB "
              f"(ratio {warc_bytes / data['zim_file_bytes']:.2f}x)")

    if args.json:
        args.json.write_text(json.dumps(data, indent=1))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
