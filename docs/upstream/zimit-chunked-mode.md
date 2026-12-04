# [zimit] Crawl a seed list in resumable chunks, with an optional S3 cache

Driver: the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)),
~25,500 pages and five years of failed attempts. Same shape as
[#333](https://github.com/openzim/zimit/issues/333) and
[#436](https://github.com/openzim/zimit/issues/436).

Needs a warc2zim carrying [openzim/warc2zim#516](https://github.com/openzim/warc2zim/pull/516):
chunking spreads records over more WARC files, which is what made that silent page loss show
up. Merged, but unreleased as of writing.

## Problem

A large crawl is all-or-nothing. Fail at 90% and you restart from zero, and there is no way to
relaunch a Zimfarm task and have it continue.

`--saveState` does not close the gap on its own. The crawler dumps `origConfig` with `state`
merged into it (`crawler.js`), and `origConfig` is `{}` unless the crawl was launched with
`--config` (`util/argParser.js`) — so a state file from a flag-driven crawl holds the state and
none of the parameters, and resuming means replaying every original flag alongside `--config`.

There is also a hard ceiling nobody has hit yet. zimit expands its seed list into one
`--seeds <url>` argument per seed (`zimit.py:948`). At 25,513 seeds that is **~1.79 MB of
argv against a 2 MiB `ARG_MAX`** — 85% of the limit, which `argv` shares with the environment.
A seed list much larger than this wiki's fails with `E2BIG`. Chunking removes that incidentally
(100 seeds is ~7 KB), but it is worth fixing on its own: the crawler accepts `--seedFile`
(alias `--urlFile`), so zimit could pass the file through instead of expanding it.

## Proposal

When a `seed_file` is given, split it into chunks, crawl each into its own collection
directory, then run warc2zim **once** over all of them.

The plumbing already exists. `find_warc_dirs()` globs `collections/crawl-*/archive/` and
returns every match, and zimit already hands all of them to warc2zim (`zimit.py:1195`). The
resulting ZIM is identical either way, since warc2zim deduplicates by path.

- **Chunk on content-defined boundaries** (a boundary where `hash(url) % K == 0`), not
  positional slices. Adding or removing one seed then perturbs one chunk instead of shifting
  every subsequent one — which is what makes a cache worth having across runs.
- **Default: on whenever `seed_file` is passed, 100 seeds per chunk**; `--chunk-size 0`
  disables. Measured overhead on a 1,000-page crawl: browser restarts 1.2% of crawl time,
  duplicated shared assets 1.3% of WARC bytes, **0% ZIM size impact**. Cheap enough to pay by
  default for a reliable build, even on a small site.
- **The chunk holding `seeds[0]` is load-bearing** and must be crawled first and treated as
  fatal. zimit passes `seeds[0]` as warc2zim's `--url` (`zimit.py:881`), and warc2zim aborts
  with `Unable to find WARC record for main page: …, aborting` (`converter.py:724`). So 255
  good chunks plus one bad one holding the home page yields no ZIM at all.

## Optional S3 cache

Upload each chunk's WARCs as it completes, and reuse them on a later run, so a dead scraper
resumes from the bucket instead of from zero.

zimit has no S3 support today — no flag, no `kiwixstorage` dependency — so this is new, and
should follow the `--s3-url-with-credentials` convention other openZIM scrapers already use.

The reuse key must fold: chunk membership, an opaque per-seed `version`, the crawler version,
and **whether the chunk completed** — caching an incomplete chunk makes the loss permanent.
Not the warc2zim version: WARCs are inputs to it, so a warc2zim upgrade should reuse them
rather than re-crawl.

## `seed_file`

Already exposed in `offliner-definition.json` as `seed_file`, alongside `scope_include_rx` and
`use_sitemap`. It also already **downloads an `https://` seed file** (`zimit.py:862`), so a URL
on a public S3 bucket works as-is. Two additions, then, not three:

- **Sign the request when the seed file's endpoint *and* bucket match the configured
  `--s3-url-with-credentials`**, so a private bucket works too. Only on a match: zimit must
  never send credentials to an unconfigured host. Both path-style and virtual-hosted-style
  forms.
- **Optional JSONL form**, `{"url": …, "version": …}` per line, where `version` is opaque:
  zimit never interprets it, only folds it into the cache key. For a wiki that is a revision
  count; for anything else, whatever the producer wants.

## Enumerating seeds

Out of scope for zimit itself — the seed list comes from whatever the site offers (for SCP, the
Crom GraphQL API; elsewhere a sitemap or an API). Where nothing enumerates, the crawler's
spidering stays the only option and chunking does not apply. The partial-capture repair in
[#625](https://github.com/openzim/zimit/issues/625) helps both cases.

## Questions

- Split this into "chunked crawling" and "S3 chunk cache", or land as one?
- Is `--chunk-size 0` worth keeping, or should chunking be unconditional with `seed_file`?
- Chunk cache TTL: one month seems a reasonable floor.
- Worth fixing the `--seeds` argv expansion separately, ahead of any of this?
