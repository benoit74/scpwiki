# Phase 3 — 1,000 pages: operational realism

Run 2026-12-03/04 · crawler 1.15.4, warc2zim + python-scraperlib patched locally ·
1,000 seeds → 27 chunks → 9,815 entries → 1.30 GiB ZIM

## Outcome: 27/27 chunks complete

| | |
|---|---|
| seed pages | 1,000 / 1,000 |
| chunks | 27, all `done` — **0 incomplete, 0 failed** |
| crawling time | 17,603 s (4.9 h) |
| pages repaired | 141+, across 13 of 27 chunks |
| crawler failures | 1, self-inflicted (see below) |

Reaching 27/27 took three re-runs, and every re-run was cheap *because* of the cache:
completed chunks were skipped or restored, and the stragglers repaired only their recorded
pages — one chunk repaired 2 pages while keeping 87 captures. The last re-run finished
in **72 s wall** against 17,603 s of cumulative crawling.

## Size, now without the Phase 1 bias

Phase 2 pinned the ten heaviest pages on the wiki and projected 42.6 GiB. Phase 3 does not
pin them (2 of the 10 appear incidentally), so this is the first trustworthy figure:

| | per seed page | at 25,513 pages |
|---|---|---|
| ZIM content | 1,503 KiB | **36.6 GiB** |
| entries | 9.8 | **~250k** |
| WARC volume | 2.21 MiB | **~55 GiB** |

WARC:ZIM ratio **1.66x**. Both must exist for the final conversion, so a worker needs
**~92 GiB of working disk**. Against the 2026-03 attempt's 28.26 GiB, this ZIM is *larger* —
consistent with that crawl being depth-limited and simply missing content.

**`warc2zim`: 176 s and peak RSS 587 MiB** over 89,121 records / 2.16 GiB of WARCs. The
dicts that dominate it scale with entry count, so a 25× corpus implies roughly
**10–15 GiB of RAM** for the full branch. That is affordable here but tight on a shared
worker, and it argues for the memory-optimal variant of the revisit fix (defer only the
revisits that *failed* rather than buffering a location per response) before Phase 4.

## Scope holds at scale

**Ad and tracking payload: 0.00%**, unchanged from Phase 2. The block rules work.

Residual junk is one entry: `scp-sandbox-3.wikidot.com`, 5 MB, 0.3%. Note it is the
sandbox's **page** host, not its `wdfiles` file store — our negative-lookahead rule only
covers `*.wdfiles.com`, so sandbox *pages* still leak. One line to fix.

The media tail is heavier than expected and is what a `mini` flavour would have targeted:
a single 74.7 MiB `audio/x-wav`, 96 MB of `video/mp4`, 77 MB of `audio/mpeg`, 120 MB of
`image/gif`. A per-asset cap would cut these; a host-based cut (the only thing `warc2zim`
supports) would not, since they are on the wiki's own file store.

## R2 — offset chains, settled

| | |
|---|---|
| seeded pages with a chain | **19 of 1,000** (1.9%) |
| chain length | min 1, median 1, **max 9** |
| distribution | 1:11, 2:3, 3:1, 4:1, 6:1, 8:1, 9:1 |
| **chains with gaps** | **0** |

The depth cap of 100 has enormous headroom against a longest chain of 9. And the mechanism
matters for only ~2% of pages — but those are precisely the pages that broke every previous
attempt, which is the whole point.

## R6 — concurrency shows up as partial captures, not failures

| `--parallel` | chunks | crawler failures | pages needing repair |
|---|---|---|---|
| 1 (Phase 2) | 8 | 0 | 19 |
| 3 | 8 | 0 | **79** (one chunk needed 43) |
| 2 | rest of Phase 3 | 1 (self-inflicted) | — |

Raising concurrency produced **no crawler failures at all** — so by exit code it looks free.
It produced roughly **4× the partial captures**, which is the silent mode. Anyone tuning
concurrency against failure rate would conclude they could push much harder.

**Recommendation for Phase 4: `--parallel 2`.** Beyond that, the repair passes the extra
concurrency generates cost more than the parallelism saves.

## Chunk size in seeds does not bound the work

Chunks seeded with 12–55 pages crawled **120–141**. Link-following inflates a chunk 3–5×,
so `maxPageLimit` is a necessary guard rail rather than a formality, and "pages per chunk"
is not a unit of work. At full branch this implies ~75,000–100,000 page loads for 25,513
seeds.

## Link integrity: 17 defects, and a large dangling tail

**17 defects** (Phase 2 had 0 at a tenth the size):

- **14 "target present in ZIM yet link points out"** — e.g. `cc-link` linking
  `https://scp-wiki.wikidot.com/` absolutely when the homepage *is* in the ZIM. A genuine
  rewriting miss worth reporting upstream once characterised.
- **3 alias-host**, all from one junk entry:
  `scp-7616/offset/{$clearance-two-image}` — an **unsubstituted Wikidot template variable**
  that reached a URL. It is not a crawled page (the include regex requires digits); some JS
  built it and the browser fetched it, so it was captured as a *resource*. Harmless but ugly.

**28,767 dangling links**, dominated by two causes, neither of which is the crawl:

- **Percent-encoded colons.** References to `component%3Atheme/1` and
  `fragment%3A…/SCP8108.mp3` against entries stored under `component:theme`. The same
  encoding-mismatch class seen with the avatars in Phase 2, now at ~19k occurrences across
  two hosts. This looks like the single highest-value remaining fix.
- **Our own `/code` exclusion**, which removes the `component:*/code/N` source pages that
  these components link to. Self-inflicted; the exclusion should be narrowed.

## One self-inflicted failure worth recording

A chunk failed three times with exit 1, instantly, because a container I had hard-killed
left `SingletonLock`/`SingletonCookie`/`SingletonSocket` in that chunk's browser profile
naming a dead container as owner, so the browser refused to start. Two fixes: clear those
files before each pass, and count retry attempts **per run** rather than cumulatively —
otherwise a chunk that exhausted its budget on a transient fault is skipped by every later
run and stays failed forever, which defeats a resumable design.

## Criteria status

1. Phase 2 criteria hold at 1,000 pages — **partly**: ads still 0%, chains still gapless,
   but link defects went 0 → 17 and the dangling tail grew.
2. Failure rate vs concurrency — **done**, and the answer is counter-intuitive (above).
3. `warc2zim` runtime and peak memory — **done**: 176 s, 587 MiB, extrapolating to
   ~10–15 GiB. Gates Phase 4; argues for the memory-optimal revisit fix first.
4. Hard-kill recovery on a different host — **partly**: recovery from the bucket is proven
   (Phase 2, and three times here), but not yet on a genuinely different machine.
5. Chain-length distribution — **done**, 0 gaps, cap has 10× headroom.
6. No regression in link integrity — **failed**: 17 defects and a 28.7k dangling tail.
   Both causes are identified and neither is the chunked crawl.
