# [zimit] A crawl can exit 0 having captured pages incompletely

**Repo:** `openzim/zimit` · **Prototype:** https://github.com/benoit74/scpwiki ·
**Needs:** no new flags, no seed list, no S3 — applies to every recipe

## The problem

When a page outruns its load budget, browsertrix logs it, moves on, records it as crawled,
and the crawl still **exits 0**. Nothing in the exit code, the stats file or the WARC says
that page was captured incompletely. The ZIM is built from it and looks fine.

This is not rare. Measured on the SCP wiki
([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)) across two phases,
**roughly 80% of crawl units contained at least one such page** — 6 of 8, then 4 of 5, then
13 of 27. The crawler reported success every time.

What it costs is invisible until you look for it. On one page, `news-11-2016`, the licensing
box credits 50 contributors; the partial capture kept **3 of their 50 avatars**. Across a
100-page sample, 64 of 101 distinct avatars were missing. Every chunk said `done`.

## Why a longer timeout is the wrong fix

Timing every page load in a repair pass: **19 of 20 succeeded within 4.1–8.6 s**. The one
failure took **321 s** against a 300 s ceiling and failed anyway — then succeeded in **8.6 s**
on the next attempt, with identical settings.

So these are **stalls, not slow pages**. No timeout value is right, waiting longer does not
unstick them, and retrying does. A control run with the original settings confirmed it:
same page, 50 of 50 avatars, 9 seconds. Every timeout in our config is now left at the
crawler's default, and one observation is worth passing on — setting `behaviorTimeout`
*below* its 90 s default is itself a way to provoke the very warning that marks a page
partial.

## Proposed fix

After the crawl, read the crawler's own log for the two messages it already emits:

```
Page load timed out, loading but slowly, skipping behaviors
Skipping behaviors for slow page
```

then re-crawl exactly those pages into the same collection, with **one worker and no link
following** (`depth: 0`, empty `include`), repeating a bounded number of times while the set
shrinks. What makes a repair succeed is isolation, not patience.

Three details that cost us time to learn:

- **Scope the log scan to the pass that just ran.** The crawler appends a log per run, so
  scanning them all keeps re-reporting a page a later pass already repaired.
- **Do not follow links on the repair pass.** Seeding one `/target-audience/offset/14` with
  link following on produced a **14-page** crawl, because the pager links its neighbours and
  they were already captured. `depth: 0` makes one page mean one page.
- **Do not retry the whole crawl unit** when repair does not fully succeed. At an 80% hit
  rate nearly everything would be re-crawled to fix one or two pages, and since the slowness
  belongs to the site, each re-crawl surfaces a *different* set and never converges. Ours
  did exactly that once and burned 5,131 s on a single unit.

## Why this should be unconditional

It needs no seed list, so it works for a spidering crawl as much as an enumerated one; it
adds no flags; and it costs nothing when nothing is partial. On a well-behaved site the log
scan finds nothing and no repair pass runs.

It is also a prerequisite for any caching of crawl results, ours included: membership and
page revisions are unchanged when a capture was merely *partial*, so an undetected partial
unit gets stored and reused indefinitely — worse than no cache, because it still looks like
it is working.

## Evidence

- `experiments/phase2/FINDINGS.md` — the 6-of-8 measurement, the avatar investigation, and
  the three hypotheses it refuted (folded licensing box, lazy loading, timeout settings)
- `experiments/phase3/FINDINGS.md` — 13 of 27 units, 141 pages repaired, and the
  concurrency result below
- Concurrency is worth knowing separately: at `--parallel 3` there were **zero crawler
  failures** but roughly **four times** the partial captures versus `--parallel 1`. By exit
  code, raising concurrency looks free.
