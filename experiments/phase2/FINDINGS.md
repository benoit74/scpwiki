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
- ~~`local--code/theme:redtape/1` vs `theme%3Aredtape/1` collapses on percent-encoding
  alone~~ — **wrong, corrected later**: those two normalise to *different* paths (the
  `local--code/` prefix differs). Percent-encoding does collapse `theme:redtape/1` and
  `theme%3Aredtape/1`, but per RFC 3986 §6.2.2.2 those are the *same* resource, so that
  merge is deduplication working as specified, not redaction. The fuzzy rule is the only
  real cause here.

Patched with a visited-set guard (`warc2zim` branch `revisit-cycle-guard`). The deeper fix
is to compare normalised paths when recording the target.

### 2. Revisit resolution loses content when a worker race reorders records

`scp-6000`'s chain was `[1, 2, 4]` in the ZIM — **offset/3 missing**. The WARC shows a
`revisit` for offset/3 pointing at offset/4, with offset/4's `response` appearing *after*
it, so warc2zim's single-pass resolution could not resolve it and dropped the record with
only a warning.

**Corrected cause (the first diagnosis here was wrong).** This is not caused by chunking.
A revisit is normally written *because* its target was already written, so the order looks
impossible — but with `workers: 2` each worker writes **its own WARC file**:

```
-0.warc.gz @16152677  revisit   /scp-6000/offset/3 -> /scp-6000/offset/4   18:19:55.433Z
-1.warc.gz @29669076  response  /scp-6000/offset/4                        18:19:55.531Z
```

98 ms apart, in different files. Worker A fetched offset/4 and registered its payload digest
in redis; worker B matched that digest and wrote a revisit — before A had flushed its own
response record. warc2zim reads files in order, meets `-0` before `-1`, and so meets the
revisit before the response exists.

So **any multi-worker crawl is exposed**, chunked or not. Confirmed by rebuilding the
Phase 1 ZIM (one chunk, same two workers): **9 unresolvable revisits**, which were simply
never looked for. Phase 1's losses were all `resize-iframe.html?<random>` cache-buster junk,
which is why nothing looked broken; Phase 2 lost a real article page.

**Fix.** `gather_information_from_warc()` already walks every record and already computes
`zim_path` for responses, so it can record response locations up front, pruned at the end of
the pass to the paths revisits actually ask for. Result on the same WARCs:

| | before | after |
|---|---|---|
| unresolvable revisits | 9 (Phase 1) / ≥1 (Phase 2) | **0** |
| `scp-6000` chain | `[1, 2, 4]` | **`[1, 2, 3, 4]`** |
| entries / articles | 1,270 / 152 | **1,278 / 153** |

**And this subsumes bug #1.** With response locations present, the self-referential revisit
loop exits immediately, so the cycle guard fired **0** times after the fix. The hang was a
downstream symptom of the same missing data. The guard is still worth keeping as
defence-in-depth, since a genuinely cyclic chain would otherwise be unbounded, but it is not
the primary fix.

## zimlint had false positives of its own (both fixed)

`scp-6789` reported a chain gap (`[4]` only). It is not loss: that page was never seeded,
and offset/4 was merely reachable as a link, so offsets 1–3 legitimately do not exist here.
**Fixed**: `--seeded-slugs` now restricts the chain check to seeded pages. Separately, passing `--in-scope
scp-wiki.net` matched `ko.scp-wiki.net` and `ja.scp-wiki.net` — the Korean and Japanese
branches — and reported 4 phantom defects; **fixed**: `--in-scope` now matches exact hosts only. Both have regression tests.

## Avatars: three wrong hypotheses, then the real finding

**101 distinct userids referenced, 37 captured.** Investigating that produced the most
useful result of this phase, after two of my own hypotheses were refuted.

**Not the folded Licensing box.** Only **59 of 466** uncaptured references sit inside a
`licensebox`; **202** are `printuser` spans outside any collapsible and 205 elsewhere. The
worst page, `news-11-2016` (140 refs), has no licensing box at all. So `--clickSelector`
on the Licensing control would reach at most ~13% of them — it is not the right lever.

**Not lazy loading.** None of the avatar `<img>` tags carry a `loading` attribute (0 of 75
on `news-11-2016`, 0 of 26 on `scp-9003`).

**Not the timeout settings either.** The missing-avatar pages correlate *perfectly* with the
19 pages that logged `Page load timed out` / `Skipping behaviors for slow page`, and
re-crawling `news-11-2016` with a larger budget captured **50 of 50** against 3 of 50 in the
Phase 2 ZIM. That looked conclusive — but a control run with the **Phase 2 settings
verbatim** also captured **50 of 50, in 9 seconds, with zero timeout events**. The variable
was Wikidot's responsiveness at crawl time, not the configuration.

(Also worth noting: `postLoadDelay` is a flat per-page cost. The 15 s used in the first
attempt would add ~106 h over 25,513 pages, so it is not a knob to reach for.)

### The real finding: a chunk can exit 0 with incomplete content

When a page outruns its load budget, browsertrix moves on, records it as crawled, and
**still exits 0**. Nothing in the exit status or the manifest says the capture was partial:

| chunk | status | exit | slow/timeout events | pages affected |
|---|---|---|---|---|
| 209c5fe00b469578 | done | 0 | 14 | 7 |
| bedd2fb93d589cb9 | done | 0 | 12 | 6 |
| 2255840804bd7064 | done | 0 | 4 | 2 |
| 3869b55a388570e6 | done | 0 | 4 | 2 |
| 2a44c6cd783013a6 | done | 0 | 2 | 1 |
| a9018006e66ec794 | done | 0 | 2 | 1 |

**6 of 8 chunks banked incomplete content as success**, 38 events over 19 pages. That is how
47 of 50 contributor avatars vanished from one page while every chunk reported `done`.

This interacts badly with §2.5: the S3 cache keys on membership and page revisions, neither
of which changes when a capture was merely *partial*. An incomplete chunk would be uploaded,
reused across every later run, and the loss made permanent — on a site whose defining trait
is being intermittently slow.

**Fixed in the runner, by repairing in place.** After the main pass, the runner reads the
logs *that pass produced* and immediately re-crawls just the pages flagged, with one worker
and a patient budget (`pageLoadTimeout` 300, `behaviorTimeout` 180, `netIdleWait` 20), into
the same collection so the chunk stays a single artifact. Rounds narrow to whatever is still
partial and stop after `--repair-rounds` (default 2); anything left keeps the chunk
`incomplete`.

Retrying the *chunk* was the wrong shape, and would barely have worked: 6 of 8 chunks had at
least one slow page, so almost every chunk would have been re-crawled in full to fix one or
two pages — and because the slowness belongs to the site rather than the page, each re-crawl
would likely surface a *different* set of slow pages and never converge, just burning the
retry budget. Repairing the affected pages re-crawls ~2 pages instead of ~20 and converges,
because a lone page with the whole browser and a 300 s budget is a genuinely easier job.

Putting the patient budget only in the repair pass also keeps it affordable: raising
`pageLoadTimeout` for the main pass would spend the extra time on the ~90% of pages that
never needed it, and `postLoadDelay` is worse still — a flat per-page cost, ~106 h over
25,513 pages at the 15 s first tried.

**An `incomplete` chunk is repaired on resume, not re-crawled.** The manifest records
*which* pages are partial, so a later run skips the main pass entirely and re-crawls only
those, keeping every capture that worked. The first cut of this got it wrong: `incomplete`
simply failed the `status == "done"` skip test, so the next run re-crawled all ~20 pages to
fix two — throwing away eighteen good captures for nothing.

`--fail-on-incomplete` is the other half of the choice: a production run should refuse to
build a ZIM with known gaps rather than ship one quietly. Default is to proceed and report,
which suits the exploratory phases.

**The S3 cache is completeness-aware.** `cache_key` folds in whether the capture was
complete, because membership and page revisions are both unchanged when a page merely
outran its load budget — so without it a partial chunk would satisfy the cache and be reused
by every later run. An incomplete chunk therefore fails `is_reusable`, but can still be
pulled down via `fetch_for_repair` so its good pages are kept and only the missing ones are
re-crawled.

Detection is scoped to one pass's log files deliberately: the crawler appends a new log per
run, so scanning them all would keep re-reporting a page a later pass had already repaired.

Verified both halves. Detection, end to end against the real crawler: a deliberately starved
config (`pageLoadTimeout: 2`) over two pages **exits 0** — so the chunk would have been
banked as success — and the detector flags exactly those two. Repair logic, by unit test:
the repair pass is seeded with the 2 flagged pages and not the other 18, uses one worker and
the patient budget, narrows across rounds, and gives up cleanly on a page that stays slow.

## S3 round trip (criteria 6 and 7)

Seeded the bucket with the Phase 2 chunks as they stood — 2 complete, 6 partial,
~170 MB — then wiped the working directory entirely and re-ran. **8/8 chunks done in
2,374 s**, with 2 served straight from cache and 6 fetched and repaired:

| chunk | pages | repaired | outcome |
|---|---|---|---|
| 8cd0537a5f3eb896, 218882baed420e29 | 11, 5 | — | restored from cache, not crawled |
| 209c5fe00b469578 | 12 | 7 | done |
| bedd2fb93d589cb9 | 14 | 6 | done |
| 2a44c6cd783013a6 | 23 | 1 (2 rounds) | done |
| 2255840804bd7064, a9018006e66ec794, 3869b55a388570e6 | 10, 16, 9 | 2, 1, 2 | done |

`target-audience/offset/14` needed **two** repair rounds, so the narrowing loop was not
decorative. Its chain is complete in the result: offsets 0–14 all present as responses.

### Timeouts: measured, then left alone

Timing every page load in the repair passes:

| | |
|---|---|
| successful loads (19 of 20) | min **4.1 s**, median **5.8 s**, max **8.6 s** |
| the one failure | **321.4 s**, hit the 300 s ceiling, failed anyway |
| that same page, next round | **8.6 s**, clean |

The same page with identical settings took 321 s and failed, then 8.6 s and succeeded. These
are **stalls, not slow pages** — so no timeout value is the right answer, and waiting longer
buys nothing while retrying clears it.

The conclusion is therefore *not* to pick a better number: `pageLoadTimeout`,
`behaviorTimeout`, `netIdleWait` and `postLoadDelay` are now left entirely at the crawler's
defaults (90, 90, 2, 0). The stall sits between the crawler and the browser where we cannot
see it, so tuning against it is tuning against noise, and a general solution should not carry
numbers fitted to one 20-page sample. It also removes a self-inflicted risk: the earlier
`behaviorTimeout: 60` was *below* the default, which is itself a way to provoke "skipping
behaviors for slow page" — one of the two signals that marks a page partial.

The repair pass consequently differs from the main pass only in scope — one worker, exactly
the pages given, no link following — so the flag is named `repair` rather than `patient`.

### The bucket must be mutable, and `check()` now proves it

The first bucket had object lock enabled and every repaired chunk failed to upload with
`AccessDenied ... object protected by object lock`. Keys are `chunk_id`-based so a re-crawl
*overwrites* its predecessor; under object lock the overwrite is refused, the partial copy
stays, and every later run fetches and repairs it again — worse than no cache, because it
still looks like it is working.

`check()` now writes the same key **twice**. Object lock refuses only the second write, so a
locked bucket passes every single-write credential check and then fails per chunk, hours in,
which is exactly how the first bucket got through. Verified against the replacement bucket.

### Repair passes must not follow links

A repair seeded with one `/target-audience/offset/14` crawled **14** pages: link following
was still enabled, the pager links its neighbours, and the include regex admits them — yet
all of those had already been captured by the main pass. Repair now runs `depth: 0` with no
include rules, so one page means one page.

## Criteria status

1. Phase 1 criteria hold at 100 pages — **yes** (0 defects, ads gone)
2. Bytes/entries per host measured, extrapolation published — **yes**, bias stated
3. Entry count by host clean — **nearly**; two draft-wiki hosts to add to `block_hosts`
4. `mini` threshold + two-flavour build — **superseded**: saves ~1%, recommend dropping
5. Chunk resume — **yes**, re-running skips all 8 completed chunks
6. S3 round trip — **yes**: wiped the working directory and rebuilt from the bucket alone,
   8/8 chunks done
7. Chunk reuse — **yes**. With all 8 chunks complete in the bucket, a run from an empty
   working directory restored **8/8 from cache in 28 s, starting zero containers** — against
   2,002 s to crawl them. A partial chunk is instead fetched and repaired page-by-page.
8. WARC:ZIM ratio — **yes**, 1.10x
9. `zimcheck -A` pass — **no**: still fails on dangling internal links (iosicons, nav social
   icons, avatars, and `component:pages/code/N`, which our own `/code` exclude removes)
