# [zimit] A crawl can exit 0 with pages captured incompletely

Found while working on the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)).

## Problem

When a page outruns its load budget, the crawler logs it, skips its behaviors, records the page
as crawled and the crawl **exits 0**. Nothing in the exit code or the WARC says that page was
captured incompletely, so the ZIM is built from it and looks fine.

On a 165-page crawl of scp-wiki, **19 pages (11.5%) finished in that state** — spread over 6 of
the 8 crawl units, every one of which reported success. The cost is invisible unless you go
looking: one of those pages has a licensing box crediting 50 contributors, and the capture kept
**3 of their 50 avatars**.

## The crawler already records this, in `pages.jsonl`

This is the part worth acting on. `LoadState` has five values, and a page that completes
normally reaches `BEHAVIORS_DONE = 4`; one whose behaviors were skipped stops at
`EXTRACTION_DONE = 3` (`util/state.ts`). `writePage()` puts that value straight into
`pages.jsonl`:

```js
const row = { id: pageid, url, title, loadState };
```

So the signal is already structured, already persisted, and already in a file warc2zim reads
(`--pages-metadata`, added in 2.4.0). Present in 1.14.1 and 1.15.2, and in the 1.15.4 zimit
pins — no crawler change needed.

Selecting on `loadState` is also strictly better than matching the crawler's log messages,
which was our first approach: it catches behaviors that *timed out* (`timedRun(...,
"Behaviors timed out")` leaves `loadState` at 3) as well as the two skip paths, and it does not
depend on log wording. One caveat — the threshold has to be conditional, since with behaviors
disabled nothing ever reaches 4.

## A longer timeout is not the fix

Timing every page load in a repair pass: **19 of 20 completed within 4.1–8.6 s**. The one
failure took **321 s** against a 300 s ceiling and failed anyway — then succeeded in **8.6 s**
on the next attempt with identical settings. These are stalls, not slow pages, so no timeout
value is right: waiting does not unstick them, retrying does.

## Proposal

After the crawl, read `pages.jsonl`, take the pages that finished below the expected
`loadState`, and re-crawl exactly those — write them to a seed file and run the same crawl
again with `depth: 0`, into the same collection — for a bounded number of rounds while the set
shrinks. No other setting needs to change; the repair differs from the main pass only in which
pages are in scope.

Three details that are easy to get wrong:

- **`depth: 0` is the operative setting.** With link following left on, seeding one paginated
  page produced a 14-page crawl, re-fetching neighbours the main pass already had. What went
  wrong on a partial page is its subresources, not link discovery.
- **Scope the selection to the pass that just ran**, or a page a later pass already repaired
  keeps being re-reported.
- **Do not retry the whole crawl.** 6 of 8 units here had at least one affected page, so that
  re-crawls nearly everything to fix one or two — and since the slowness belongs to the site,
  each attempt surfaces a different set and may never converge.

Our prototype also drops the repair pass to a single worker, but we have no evidence that this
matters and are not proposing it: the repair timings above were simply measured that way, and
we never ran the comparison. Keeping the crawl's normal worker count is the better default
until someone shows otherwise.

## Why it should be unconditional

The repair's seed list is derived from `pages.jsonl`, not supplied by the user, so this needs
no flags and works for a spidering crawl as much as an enumerated one. It costs nothing when
nothing is partial: on a well-behaved site the selection is empty.

## One more observation, offered with a caveat

Running three crawler processes in parallel on one host took the affected pages from 19 to
**79 of the same 165**, while still producing **zero non-zero exits**. So by exit code the extra
concurrency looks free, and anyone tuning against failure rate would conclude they could push
much harder.

The caveat: that was three separate crawler containers under our own orchestration, not the
crawler's own `--workers`. We have not tested whether `--workers` behaves the same way, so
treat it as a hypothesis worth checking rather than a result about that flag.

Prototype: https://github.com/benoit74/scpwiki
