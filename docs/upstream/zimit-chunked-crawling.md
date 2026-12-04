# [zimit] Crawl a seed list in chunks, so a failure does not cost the whole crawl

> Filed as https://github.com/openzim/zimit/issues/627, PR https://github.com/openzim/zimit/pull/631
Driver: the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)),
~25,500 pages and five years of failed attempts. Same shape as
[#333](https://github.com/openzim/zimit/issues/333) and
[#436](https://github.com/openzim/zimit/issues/436).

Needs a warc2zim carrying [openzim/warc2zim#516](https://github.com/openzim/warc2zim/pull/516)
(merged, unreleased as of writing): chunking spreads records over more WARC files, which is
what made that silent page loss show up.

## Problem

A large crawl is all-or-nothing. Fail at 90% and you restart from zero, and there is no way to
relaunch a Zimfarm task and have it continue.

`--saveState` does not close the gap on its own. The crawler dumps `origConfig` with `state`
merged into it (`crawler.js`), and `origConfig` is `{}` unless the crawl was launched with
`--config` (`util/argParser.js`) — so a state file from a flag-driven crawl holds the state and
none of the parameters, and resuming means replaying every original flag alongside `--config`.

## Proposal

When a `seed_file` is given, split it into chunks, crawl each into its own collection
directory, then run warc2zim **once** over all of them.

The plumbing already exists. `find_warc_dirs()` globs `collections/crawl-*/archive/` and
returns every match, and zimit already hands all of them to warc2zim (`zimit.py:1195`). The
resulting ZIM is identical either way, since warc2zim deduplicates by path.

- **Chunk on content-defined boundaries** (a boundary where `hash(url) % K == 0`), not
  positional slices. Adding or removing one seed then perturbs one chunk instead of shifting
  every subsequent one. That matters little for a single run, but it is what makes chunk
  identity stable across runs — and so what makes a cache possible later
  ([#628](https://github.com/openzim/zimit/issues/628)).
- **Default: on whenever `seed_file` is passed, 100 seeds per chunk.** Measured overhead on a
  1,000-page crawl: browser restarts 1.2% of crawl time, duplicated shared assets 1.3% of WARC
  bytes, **0% ZIM size impact**. Cheap enough to pay by default for a reliable build, even on a
  small site: it would be a shame to lose a 1,000-page ZIM for want of 10 chunks.
- **`--chunk-size 0` disables it.** Not recommended, but worth having while nobody has much
  experience with this.
- **The chunk holding `seeds[0]` is load-bearing** and must be crawled first and treated as
  fatal. zimit passes `seeds[0]` as warc2zim's `--url` (`zimit.py:881`), and warc2zim aborts
  with `Unable to find WARC record for main page: …, aborting` (`converter.py:724`). So 255
  good chunks plus one bad one holding the home page yields no ZIM at all.

## Scope

Chunking only applies where the seeds are known up front. Where nothing enumerates the site,
the crawler's spidering stays the only option and this does not apply — enumeration itself is
the caller's problem (for SCP, a GraphQL API; elsewhere a sitemap). The partial-capture repair
in [#625](https://github.com/openzim/zimit/issues/625) helps both cases.
