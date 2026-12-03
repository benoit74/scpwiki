# Phase 2 — 100 pages: calibrate cost and scope

Run 2026-12-03 · crawler 1.15.4, warc2zim + python-scraperlib patched locally ·
100 seeds → 165 pages → 8 chunks → 154.7 MiB ZIM (1,270 entries, 152 articles)

## Headline results

| Measure | Phase 1 | Phase 2 | |
|---|---|---|---|
| ad/tracking share of bytes | 21.21% | **0.00%** | blockRules work |
| zimlint defects | 30 | **0** | fuzzy rules hold |
| offset chains / with gaps | 5 / 0 | 11 / 2 | see below |
| WARC : ZIM ratio | 1.05x | 1.10x | |
| content per seed page | 5,319 KiB | 1,739 KiB | Phase 1 was the heaviest pages |
| entries per seed page | 42.0 | 12.7 | |

Crawl: 8 chunks, 2,002 s (33 min), **zero retries**, every chunk exit 0. Chunk durations
were wildly uneven — 56 s and 540 s for 11 and 12 pages respectively — so duration tracks
Wikidot's mood far more than page count. That argues for generous `maxPageRetries` (already
set) and against tuning K for throughput.

## Scope is now clean

Ads, trackers and consent managers are **completely gone**: 0 bytes, down from 11.55 MB.
`--blockRules` with host-anchored patterns plus `--blockAds` did it; zimit's `/etc/hosts`
blocklist alone had caught none of them.

Residual junk is tiny but non-zero: `scp-sandbox-3.wdfiles.com` (8 entries, 0.26%) and
`kaktuskontainer.wdfiles.com` (4 entries, 0.15%) — draft/user wikis that §4.4 lists but
that are not yet in `block_hosts`. Easy fix for Phase 3.

## The `mini` flavour is moot — Q2 should be revisited

With scope this tight there is almost no third-party media left to cut:

- the wiki's **own** hosts are **92.7%** of content bytes
- **images are 79.2%** of content bytes (png 103.9 MB + jpeg 33.2 MB of 169.8 MB)
- every third-party media host §4.3 named amounts to **1.18%** — just
  `upload.wikimedia.org` at 2.1 MB; no imgur, anchor.fm, wixmp or tumblr bytes at all

So a host-based `mini` would save ~1%, which does not justify a flavour. The old ZIM's
~7 GiB of third-party media was a symptom of the uncontrolled crawl, not of the content.
**Recommendation: drop the two-flavour plan.** If the ZIM must shrink, the only lever that
reaches 79% of the bytes is per-asset size capping or image recompression, and `warc2zim`
offers neither.

## Size projection, with its bias stated

1,739 KiB and 12.7 entries per seed page → **42.3 GiB and ~324k entries** at 25,513 pages.

**This is an over-estimate.** The sample pins the 10 Phase 1 pages, which were deliberately
the heaviest and most pathological on the wiki. Netting them out puts the other 90 pages
near 1.44 MiB each, i.e. roughly **36 GiB**. Either way it exceeds the 2026-03 ZIM's
28.26 GiB — plausibly because that crawl was depth-limited and simply missed images. Phase 3
at 1,000 pages settles it, and it should not pin Phase 1's set.

## Two warc2zim bugs, both found here, both patched locally

### 1. Infinite loop in `resolve_revisit_payload` (hangs the build)

The build wedged at record 1,572 of 7,119, burning 100% CPU with no output, reproducibly at
the same record across two runs.

`revisit_targets` is keyed by **ZimPath**, but the self-reference guard in
`add_items_for_warc_record` compares **raw URLs**:

```python
if not refers_to_uri or refers_to_uri == url:
    return
```

So two URLs that differ only in ways normalisation erases record a path as its own revisit
target, and this loop never terminates:

```python
while current not in self.response_locations:
    next_target = self.revisit_targets.get(current)   # returns `current`
```

**133 of 253 revisit pairs in this crawl have distinct raw URLs that normalise to one
ZimPath.** Two causes, and only one is ours:

- our `scp_interwiki_frame` fuzzy rule drops `pagename`, so
  `…pagename=scp-5753` → `…pagename=scp-539` collapses;
- **`local--code/theme:redtape/1` vs `theme%3Aredtape/1` collapses on percent-encoding
  alone** — no rule involved, so vanilla crawls can hit this too.

Patched with a visited-set guard (`warc2zim` branch `revisit-cycle-guard`). The deeper fix
is to compare normalised paths when recording the target.

### 2. Single-pass revisit resolution silently loses content

`scp-6000`'s chain is `[1, 2, 4]` in the ZIM — **offset/3 is missing**. The WARC shows why:

```
response  /scp-6000/offset/1
response  /scp-6000/offset/2
revisit   /scp-6000/offset/3  ->  /scp-6000/offset/4
response  /scp-6000/offset/4        <-- AFTER the revisit that needs it
```

warc2zim resolves revisits in one pass, so a revisit preceding its target's response cannot
be resolved and the record is dropped with only a warning. Phase 1 (one crawl) never hit it;
8 chunks reorder records enough that it bites. **This is silent page loss and must be fixed
before Phase 4** — properly, by deferring unresolved revisits to a second pass rather than
by guarding.

## zimlint has false positives of its own

`scp-6789` reported a chain gap (`[4]` only). It is not loss: that page was never seeded,
and offset/4 was merely reachable as a link, so offsets 1–3 legitimately do not exist here.
**zimlint must only check chains for seeded pages.** Separately, passing `--in-scope
scp-wiki.net` matched `ko.scp-wiki.net` and `ja.scp-wiki.net` — the Korean and Japanese
branches — and reported 4 phantom defects; the alias list must be exact hosts.

## Avatars are genuinely incomplete at scale

**101 distinct userids referenced, 37 captured, 64 missing.** Phase 1's clean 12-of-12 was
misleading: those 10 pages credited few contributors, whereas the homepage lists ~100. So
this is a real gap, not an artifact, and it matters given avatars are wanted.
`userkarma.php` remains at zero entries. Both sit inside folded `collapsible-block`s, which
is the leading suspect and is testable with `--clickSelector`.

## Criteria status

1. Phase 1 criteria hold at 100 pages — **yes** (0 defects, ads gone)
2. Bytes/entries per host measured, extrapolation published — **yes**, bias stated
3. Entry count by host clean — **nearly**; two draft-wiki hosts to add to `block_hosts`
4. `mini` threshold + two-flavour build — **superseded**: saves ~1%, recommend dropping
5. Chunk resume — **yes**, re-running skips all 8 completed chunks
6. S3 round trip — **blocked on credentials**
7. Chunk reuse — **blocked on credentials**
8. WARC:ZIM ratio — **yes**, 1.10x
9. `zimcheck -A` pass — **no**: still fails on dangling internal links (iosicons, nav social
   icons, avatars, and `component:pages/code/N`, which our own `/code` exclude removes)
