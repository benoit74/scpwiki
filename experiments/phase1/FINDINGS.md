# Phase 1 — 10 pages: does the mechanism work?

Run 2026-12-03 · crawler 1.15.4 + warc2zim via `local-zimit-proc:latest` ·
10 seeds → 37 pages captured → 38 MB ZIM (54.5 MB uncompressed, 436 entries)

## Verdict: the core mechanism works. Four defects found, all diagnosed.

### ✅ Offset chains: complete, contiguous, zero gaps

The central claim of the design held. Link-following restricted to an offset-only
include regex, with `depth: 100`, captured every chain in full:

| Page | Offsets captured | Chain end verified live | Link form exercised |
|---|---|---|---|
| scp-2998 | 1–9 | `offset/9` has no successor | relative |
| scp-4558 | 1–5 | — | **alias host over http** |
| scp-6000 | 1–4 | `offset/4` has no successor | absolute canonical |
| scp-9003 | 1–2 | `offset/2` → `offset/0` (excluded) | absolute canonical |
| scp-9001 | 1 | `offset/1` has no successor | relative |

Each chain's last page was re-fetched live to confirm it ends naturally rather than
being truncated at the depth cap — the R2 failure mode. None were truncated.

**Correction to §1.1 of the design:** scp-2998's chain is **9 long, not 12**. Offsets
≥10 return HTTP 200 with an empty listing and no pager link, so they are reachable only
by guessing URLs and are not part of the chain. The earlier "≥12" came from probing
`offset/12` directly and seeing a 200.

`/offset/0` exclusion also proved its worth: scp-9003's pager links *back* to `offset/0`,
which would otherwise have been captured as a duplicate of the base page.

### ✅ Rendering: every subresource resolves inside the ZIM

All 10 pages were served from `kiwix-serve` and every stylesheet, script, image **and
iframe** was resolved against the ZIM: 100% present. Including the two that matter most:

- `interwiki.scpwiki.com/interwikiFrame.html?…&pagename=<page>` — the sidebar
- `interwiki.scpwiki.com/styleFrame.html?priority=N&theme=…` — Wikidot's theme-CSS
  injection iframes (7 distinct, shared across pages)

### 🔴 Ad and tracking payload is 21.2% of the ZIM — and zimit's blocklist misses it

**11,551,219 of 54,488,869 bytes.** By host: `srv.scalibur.io` 12.9%,
`cdn.confiant-integrations.net` 2.4%, `rumcdn.geoedge.be` 2.1%, `s.nitropay.com` 2.0%,
`consent.nitrocnct.com` 1.8%.

zimit's image pulls `hosts.anudeep.me/mirror/adservers.txt` into `/etc/hosts` via
`entrypoint.sh`, and that ran — these hosts simply are not on that list. `--blockAds` was
*not* set in this run, so Phase 2 must test it; but given nitropay was already named on
#402 back in 2022 and still gets through, explicit `blockRules` for these hosts are likely
needed regardless. This is the single largest cheap win on size.

### 🔴 R4 confirmed: alias hosts duplicate content and break 30 links

- **30 escaped links** of the form `scp-wiki.wikidot.com/scp-173 → https://scpwiki.com/scp-173`,
  where the target *is* in the ZIM under the canonical host. 3 per page × 10 pages.
- **scp-4558's chain is stored under alias hosts only**: 5 entries under `scpwiki.com` and
  5 under `www.scp-wiki.net`, none under the canonical host. The chain is still *navigable*
  (the base page's rewritten link resolves), but the content is duplicated and sits at a
  non-canonical path. The same page also retains an un-rewritten absolute
  `http://www.scp-wiki.net/scp-4558/offset/1`.
- `zimcheck` independently flags `Redundant Data: …/scp-wiki.wikidot.com/local--favicon/favicon.gif
  and …/scpwiki.com/local--favicon/favicon.gif`.

Confirms the fix is a host-canonicalisation fuzzy rule in python-scraperlib (§4.6).

### ✅ R5 settled, with a stronger result than expected

**All ten `interwikiFrame.html?…&pagename=<page>` URLs share one payload digest**
(`sha256:b0982d75…`): 1 response + 9 revisits in the WARC. The `pagename` parameter does
not change the bytes — the frame is a shell that fetches its data client-side.

So a fuzzy rule dropping `pagename` collapses **one entry per page into one entry total,
with zero content loss**. At 25,513 pages that is ~25.5k entries removed, which is exactly
the 21,584 `interwiki.scpwiki.com` entries seen in the 2026-03 ZIM — mechanism confirmed.

`styleFrame.html` needs no rule: only 7 distinct theme URLs exist and they dedupe naturally.

A second rule candidate from `zimcheck`: `d3g0gp89917ko0.cloudfront.net/v--<hash>/common--theme/base/css/style.css`
appears under two version hashes with identical content.

### 🟡 zimcheck fails on dangling internal links

Two classes, both real but cosmetic:

- `local--iosicon/iosicon_57.png` etc. — Apple touch icons referenced in `<head>` that no
  browser fetches, so they were never captured. 131 refs.
- `..` resolving to `-/scp-wiki.wikidot.com/scp-2998/` — a **trailing-slash mismatch**: the
  base page is stored without the trailing slash. zimit already has
  `tests/test_trailing_slash_redirect.py`, so this is a known class.
- 207 refs to `www.wikidot.com/avatar.php?userid=…` (author avatars). That host is slated
  for blocking (§4.4, 19% of the old ZIM's entries), which removes the entries but leaves
  the links dangling. **Decision needed:** block and accept dangling avatars, or keep them.

## Methodology corrections

**The Phase 1 criterion as written was wrong.** "Zero internal links resolving outside the
ZIM" is unachievable for a 10-page subset: 4,755 of the 7,159 links point at the other
25,503 pages of the wiki, which is correct behaviour, not a defect. zimlint now classifies
escaped links three ways — *target present in ZIM* (always a bug), *alias host, path present
canonically* (the R4 bug), and *target absent* (expected for a subset, a defect only for a
full branch). Only the first two count as defects.

**A third zimlint bug, and a bug in the render check.** The chain checker and the dangling
grouping both matched hosts against the raw entry path, forgetting warc2zim's `-/` namespace
prefix — so the chain checker reported "0 chains found" on a ZIM containing 26 offset
entries. Separately, the first render check resolved **protocol-relative** iframe srcs
(`//interwiki.scpwiki.com/…`) with `urljoin` against the kiwix-serve URL, which turned them
into requests to the *live internet*; it reported "18 missing iframes" for iframes that were
present all along.

## Reproducing

    experiments/phase1/run.sh
