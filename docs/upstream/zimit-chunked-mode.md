# [zimit] Crawl a seed list in resumable chunks, with an optional S3 cache

Driver: the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)),
~25,500 pages and five years of failed attempts. Same shape as
[#333](https://github.com/openzim/zimit/issues/333) and
[#436](https://github.com/openzim/zimit/issues/436).

Depends on the warc2zim revisit fix (filed separately) — chunking reorders WARC records across
files, which is exactly what exposes that silent page loss. Chunking must not default on before
it lands.

## Problem

A large crawl is all-or-nothing. Fail at 90% and you restart from zero; there is no way to
relaunch a Zimfarm task and have it continue. `--saveState` helps within one container, but the
state file isn't self-contained when the crawler was launched from CLI flags (crawler.js:2263
merges state into `origConfig`), so resuming means replaying the original flags alongside
`--config`.

## Proposal

When a `seed_file` is given, split it into chunks, crawl each into its own collection
directory, then run warc2zim **once** over all of them. The plumbing already exists:
`find_warc_dirs()` combines multiple collection dirs and warc2zim accepts multiple WARC
inputs — the ZIM is identical either way, since warc2zim deduplicates by path.

- **Chunk on content-defined boundaries** (boundary where `hash(url) % K == 0`), not positional
  slices. Adding or removing one seed then perturbs one chunk instead of shifting every
  subsequent one — which is what makes a cache worth having across runs.
- **Default: on whenever `seed_file` is passed, 100 seeds per chunk**; `--chunk-size 0`
  disables. Measured overhead on 1,000 pages: browser restarts 1.2% of crawl time, duplicated
  shared assets 1.3% of WARC bytes, **0% ZIM size impact**. Cheap enough that paying it by
  default to get a reliable build is the right trade even on a small site.
- **`seeds[0]`'s chunk is load-bearing** and must be special-cased: warc2zim aborts with
  `Unable to find WARC record for main page`, so 255 good chunks plus one bad one holding the
  home page yields no ZIM at all. It should be crawled first and treated as fatal if it fails.

## Optional S3 cache

With `--s3-url-with-credentials`, upload each chunk's WARCs as it completes and reuse them on a
later run. A dead scraper then resumes from the bucket instead of from zero.

Reuse key must fold: chunk membership, an opaque per-seed `version`, the crawler version, and
**whether the chunk completed** — caching an incomplete chunk makes the failure permanent. Not
the warc2zim version: WARCs are inputs to it, so a warc2zim upgrade should reuse them, not
re-crawl.

## `seed_file`

Already exposed in `offliner-definition.json` (snake_case), alongside `scope_include_rx` and
`use_sitemap`. Two additions:

- **Accept a full S3 URL** (host + bucket): a plain GET for a public bucket, signed only when
  that URL's endpoint **and** bucket match the configured `--s3-url-with-credentials` — zimit
  must never send credentials to an unconfigured host. Both path-style and virtual-hosted-style
  forms.
- **Optional JSONL form**, `{"url": ..., "version": ...}` per line, where `version` is opaque:
  zimit never interprets it, only folds it into the cache key. For a wiki that's a revision
  count; for anything else, whatever the producer wants.

## Enumerating seeds

Out of scope for zimit itself — the seed list comes from whatever the site offers (for SCP, the
Crom GraphQL API; elsewhere a sitemap or an API). Where no enumeration exists, the crawler's
spidering stays the only option, and chunking simply doesn't apply. The partial-capture repair
filed separately helps both cases.

## Questions

- Split this into "chunked crawling" and "S3 chunk cache", or land as one?
- Is `--chunk-size 0` worth keeping, or should chunking be unconditional with `seed_file`?
- Chunk cache TTL: one month seems a reasonable floor.

Prototype (host-side, not a zimit patch): https://github.com/benoit74/scpwiki
