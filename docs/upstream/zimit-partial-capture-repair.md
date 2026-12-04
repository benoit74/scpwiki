# [zimit] A crawl can exit 0 with pages captured incompletely

Found while working on the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)).

## Problem

When a page outruns its load budget, browsertrix logs it, moves on, records it as crawled, and
the crawl **exits 0**. Nothing in the exit code, the stats file or the WARC indicates that page
was captured incompletely. The ZIM is built from it and looks fine.

It is common rather than exceptional: across two phases of crawling scp-wiki, **roughly 80% of
crawl units contained at least one such page**. The cost is invisible unless you look — on one
page whose licensing box credits 50 contributors, the partial capture kept **3 of their 50
avatars**, while the crawl reported success.

## A longer timeout is not the fix

Timing every page load in a repair pass: **19 of 20 completed within 4.1–8.6 s**. The one
failure took **321 s** against a 300 s ceiling and failed anyway — then succeeded in **8.6 s**
on the next attempt with identical settings. These are stalls, not slow pages, so no timeout
value is right: waiting does not unstick them, retrying does.

(Worth knowing separately: setting `behaviorTimeout` *below* its 90 s default is itself a way
to provoke the warning that marks a page partial.)

## Proposal

After the crawl, read the crawler's own log for the two messages it already emits —
`Page load timed out, loading but slowly, skipping behaviors` and
`Skipping behaviors for slow page` — then re-crawl exactly those pages into the same
collection with **one worker and no link following** (`depth: 0`, empty `include`), for a
bounded number of rounds while the set shrinks. What makes a repair succeed is isolation, not
patience.

Three details that are easy to get wrong:

- **Scope the log scan to the pass that just ran.** The crawler appends a log per run, so
  scanning all of them keeps re-reporting a page a later pass already repaired.
- **No link following on the repair pass.** Seeding one paginated page with it enabled produced
  a 14-page crawl, re-fetching neighbours the main pass already had.
- **Do not retry the whole crawl.** At an 80% hit rate that re-crawls nearly everything to fix
  one or two pages, and since the slowness belongs to the site each attempt surfaces a
  different set.

## Why it should be unconditional

No seed list, no flags, no S3 — so it works for a spidering crawl as much as an enumerated one,
and costs nothing when nothing is partial: on a well-behaved site the log scan finds nothing.

Also relevant: concurrency makes this worse invisibly. At `--parallel 3` we saw **zero crawler
failures** but roughly **four times** the partial captures versus serial crawling. Tuning
concurrency against exit codes alone will mislead.

Prototype: https://github.com/benoit74/scpwiki
