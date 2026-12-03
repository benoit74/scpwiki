"""Generate a controlled static site and serve it slowly, for the R0 experiment.

R0 asks whether browsertrix's own `--saveState` / `--restartsOnError` already
resume an interrupted crawl (docs/design.md §3 R0). Answering that needs a crawl
we can interrupt at a known point and verify exhaustively, so we use a synthetic
site rather than scp-wiki: no politeness concerns, fully reproducible, and every
expected entry is known up front.

Each page carries a unique image (so per-page capture can be verified) and links
a single shared stylesheet (so cross-segment duplication can be counted, which
also pre-measures R1).
"""

import argparse
import functools
import http.server
import socketserver
import struct
import time
import zlib
from pathlib import Path

PAGE_COUNT = 60


def _png(red: int, green: int, blue: int) -> bytes:
    """Build a minimal valid 1x1 PNG of the given colour, without Pillow."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = bytes([0, red, green, blue])  # one scanline: filter byte + RGB pixel
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def generate(root: Path, count: int = PAGE_COUNT) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "common.css").write_text(
        "body{font-family:sans-serif;margin:2rem;background:#fafafa}"
        "h1{color:#334}\n"
    )
    links = "\n".join(
        f'<li><a href="page-{n:03d}.html">Page {n:03d}</a></li>'
        for n in range(1, count + 1)
    )
    (root / "index.html").write_text(
        '<!DOCTYPE html><html><head><meta charset="utf-8"><title>R0 index</title>'
        '<link rel="stylesheet" href="common.css"></head>'
        f"<body><h1>R0 test site</h1><ul>{links}</ul></body></html>"
    )
    for n in range(1, count + 1):
        (root / f"img-{n:03d}.png").write_bytes(_png(n * 4 % 256, 99, 200))
        (root / f"page-{n:03d}.html").write_text(
            '<!DOCTYPE html><html><head><meta charset="utf-8">'
            f"<title>R0 page {n:03d}</title>"
            '<link rel="stylesheet" href="common.css"></head>'
            f"<body><h1>Page {n:03d}</h1>"
            f'<p>marker-{n:03d}-unique-content</p>'
            f'<img src="img-{n:03d}.png" alt="swatch {n:03d}">'
            '<p><a href="index.html">back to index</a></p>'
            "</body></html>"
        )
    print(f"generated {count} pages + {count} images + css + index in {root}")


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    """Static handler with a fixed per-request delay.

    The delay is what makes the interrupt point controllable: it stretches a
    60-page crawl over tens of seconds so we can stop it mid-flight reliably,
    rather than racing a crawl that finishes in two seconds.
    """

    delay = 0.4

    def log_message(self, *args, **kwargs):  # noqa: ARG002 - silence per-request noise
        pass

    def do_GET(self):  # noqa: N802 - name fixed by BaseHTTPRequestHandler
        time.sleep(self.delay)
        super().do_GET()


def serve(root: Path, port: int, delay: float) -> None:
    handler = functools.partial(SlowHandler, directory=str(root))
    SlowHandler.delay = delay
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("0.0.0.0", port), handler) as httpd:  # noqa: S104
        print(f"serving {root} on port {port} with {delay}s delay", flush=True)
        httpd.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--delay", type=float, default=0.4)
    parser.add_argument("--count", type=int, default=PAGE_COUNT)
    parser.add_argument("--serve", action="store_true", help="serve after generating")
    args = parser.parse_args()
    generate(args.root, args.count)
    if args.serve:
        serve(args.root, args.port, args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
