# [zimit] Crawl very large sites as resumable chunks

**Repo:** `openzim/zimit` · **Answers:** [#436](https://github.com/openzim/zimit/issues/436)
(resume failed crawls) and [#333](https://github.com/openzim/zimit/issues/333) (large sites
in a reasonable manner) · **Prototype:** https://github.com/benoit74/scpwiki

Proposal for a `zimit` mode that crawls from a seed list in bounded, independently
resumable chunks, caches finished chunks in S3, and converts once at the end. Built and
exercised on the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402),
25,513 pages) through 10-, 100- and 1,000-page phases.

## Why the existing pieces are not enough

**`--saveState` already works**, which surprised me — a crawl hard-killed at 22 of 61 pages
resumed and finished `crawled: 61, failed: 0`, and both segments' WARCs combined into one
complete ZIM. So #436 is closer than it looks. But:

- **The state file is not self-contained when the crawl is launched from CLI flags.** The
  crawler merges state into its *original config* (`crawler.js:2263`), so from flags
  `origConfig` is empty and the saved YAML holds only `state:` — no seeds, no scope.
  Resuming means replaying every flag *and* passing `--config <state>`. Since
  `get_crawler_cmd_line()` builds an argument list, **a zimit-driven resume must either
  replay that list or launch the crawler from a generated config file.** The latter is
  cleaner and worth doing for #436 on its own.
- saveState resumes *one frontier*. It gives nothing for scope control, per-unit retry,
  durability across machines, or incremental re-crawl.

## The shape

1. **enumerate** — a seed list, from whatever the site offers. `--seedFile` already accepts
   a local path or an HTTP URL, so this needs no zimit change at all; for SCP it is a script
   querying a third-party index.
2. **chunk** — split the list on **content-defined** boundaries (a boundary where
   `hash(url) % K == 0`), not positional ones. This is the crux: with positional boundaries
   one new page shifts every later chunk's membership and invalidates the whole cache on the
   next enumeration. Measured: inserting one page left 201 of 202 chunks reusable.
3. **crawl** each chunk into its own collection, with `--saveState` *inside* the chunk as a
   second line of defence.
4. **repair** — see below; this turned out to be the load-bearing part.
5. **cache** — upload finished chunks to S3 keyed on `chunk_id`, with a reuse key folding in
   membership, each page's upstream revision, the crawler version, and completeness.
6. **convert** once over every chunk's archive directory.

## Where the seed list comes from, generically

A ladder, most to least portable. The first rung turns out to cover far more than I
assumed:

1. **`sitemap.xml`** — the standard, already supported by `--useSitemap`, and it very
   often carries `<lastmod>`, which *is* the staleness key the cache needs. The SCP wiki
   publishes one in `robots.txt`: a sitemap index of 17 files, ~10,000 URLs each, with
   `<lastmod>` on 10,000 of 10,001 entries in the first file. **I used a third-party index
   without checking for this first, which was a mistake** — see the caveat below.
2. **A platform API with a modification timestamp** — WordPress `wp-json/.../posts`
   (`modified`), Discourse, GitLab/Gitea, Wikidot via a third-party index. Site-specific
   but mechanical.
3. **The site's own "all pages" or archive index**, usually paginated. Scrapeable, but the
   most site-specific rung and the least likely to carry timestamps.
4. **A previous crawl of the same site.** This is the one worth emphasising: once a site has
   been crawled, its `pages.jsonl` *is* the seed list. An unenumerable site becomes an
   enumerable one after the first pass, so the first run is the only one that must spider.
5. **A CDX index** (Wayback) for the domain — third party and incomplete, but a real
   fallback.

**Staleness when the index has no timestamp.** HTTP conditional requests look like the
generic answer and mostly are not: the SCP wiki sends `cache-control: no-store`, no
`Last-Modified`, and an `ETag` that **changes between two identical requests** — so a
cheap HEAD probe would mark every page stale forever. Worth attempting per site and
verifying with exactly that double-request check before trusting it. Where nothing is
available, the cache degrades to a TTL, which is still better than nothing.

**Caveat on rung 1 for our case:** the sitemap lists ~170,000 URLs against the 25,513
content pages the third-party index reports, so it evidently includes forum threads, system
pages and per-page variants. Sitemap enumeration would therefore still need the filtering
and classification work — and it gives no category, tags or rating, which is what let us
draw a stratified sample. So the right default is *sitemap first, with a per-site filter*,
falling back to an index API when one exists and offers more.

## When you cannot enumerate at all

The chunked design assumes a list, but it does not have to be given one up front — it can
own the frontier instead:

- **Persist the frontier outside the crawler** as `url -> state`. Crawl a bounded slice,
  harvest the in-scope links it discovered, write them back, repeat. Each chunk is a
  wavefront slice, and the run is resumable because the frontier is durable rather than
  living in the crawler's redis.
- **Shard by URL hash, not by position.** Content-defined boundaries need a complete,
  sortable list; a frontier does not have one, and discovery order varies between runs. If a
  URL's chunk is `hash(url) % N` then its chunk is fixed forever regardless of when it was
  discovered, which is what keeps the cache valid. The cost is losing locality — a shard
  mixes unrelated pages — and that N must be chosen up front, since changing it reshuffles
  everything.
- **A dry-run discovery pass** (`--dryRun`) can enumerate without writing WARCs, but it
  still loads every page in a browser, so it is not cheap — it mainly saves the conversion,
  not the crawl. Reusing the previous run's `pages.jsonl` (rung 4) is the better trade.

So the honest summary: enumeration is an *optimisation* that buys positive scope control,
a real progress fraction and stable chunk identity. Without it the chunked machinery still
works via hash sharding and a durable frontier; you lose the progress fraction and the
locality, and the first run cannot be bounded in advance.

### `#333`'s caching question has a concrete answer

> most pages are however static … some caching could definitely help, but I have no idea how
> we could implement this

If the site's index exposes a per-page revision or mtime, fold a digest of it into the chunk's
reuse key. A chunk is then reusable iff its membership *and* its pages' revisions are
unchanged. For SCP, Crom exposes `revisionCount` for 100% of pages. With all chunks cached, a
1,000-page run restored **8/8 chunks in 28 s, starting zero containers**, against 2,002 s to
crawl them.

Useful asymmetry: the **warc2zim version must not invalidate chunks**. Chunks hold raw
captures, so a conversion-side fix re-applies to the whole corpus by re-running the final
step — minutes, not days. The crawler version does invalidate.

## The finding that matters most: exit 0 does not mean the content is complete

When a page outruns its load budget the crawler moves on, records it as crawled, and **exits
0**. Nothing in the exit status says the capture was partial.

This is not an edge case. Across two phases, **roughly 80% of chunks** had at least one such
page (6 of 8, then 4 of 5). On one page that silently cost **47 of 50 contributor avatars**
while its chunk reported `done`.

It also defeats the cache: membership and revisions are unchanged when a capture was merely
*partial*, so an incomplete chunk would be stored and reused forever — worse than no cache,
because it still looks like it is working.

So the runner parses the logs *of the pass it just ran* for `Page load timed out` /
`Skipping behaviors for slow page`, then immediately re-crawls **only** those pages, with one
worker and no link following, into the same collection. Anything still partial keeps the
chunk `incomplete`, which is recorded page-by-page so a later run — even on a fresh host
restoring from S3 — repairs those pages rather than the chunk.

Two things learned the hard way here:

- **Retrying the chunk is the wrong shape.** At an 80% hit rate nearly every chunk would be
  re-crawled in full to fix one or two pages, and since the slowness belongs to the site, each
  re-crawl surfaces a *different* set and never converges.
- **Do not tune timeouts.** Timing every repair load: 19 of 20 succeeded within 4.1–8.6 s; the
  one failure took 321 s against a 300 s ceiling and failed anyway, then succeeded in 8.6 s on
  retry. These are stalls, not slow pages, so no timeout value is right and every setting is
  left at the crawler's default. Note also that setting `behaviorTimeout` *below* its 90 s
  default is itself a way to provoke the very warning that marks a page partial.

## What the change actually looks like

Smaller than I expected, because three things already hold:

- **The crawler is already a plain subprocess** (`zimit.py:1169`,
  `subprocess.run(crawler_args)`). There is no container-in-container problem to solve
  inside zimit — that only exists in my host-side prototype, which shells out to
  `docker run` because it orchestrates from outside.
- **`find_warc_dirs()` already returns many directories** and logs "combining pages from
  all of them", globbing `collections/crawl-*/archive/`. Name each chunk's collection
  `crawl-chunk-<id>` and the existing lookup finds them all, unchanged.
- **`warc2zim` already accepts several WARC directories** as positional arguments.

So the whole conversion half needs no changes. The diff is confined to replacing one
`subprocess.run` with a loop:

```python
    else:
        if known_args.chunk_size:
            # Each chunk crawls into its own collection; everything downstream is
            # unchanged, because find_warc_dirs() already combines them.
            warc_files = run_chunked_crawl(
                known_args, crawler_args, temp_root_dir, seeds
            )
        else:
            logger.info(f"Running browsertrix-crawler crawl: {cmd_line}")
            crawl = subprocess.run(crawler_args, check=False)
            ...                      # existing soft-limit / error handling, untouched
            warc_files = find_warc_dirs(temp_root_dir, known_args.collection)
```

and `run_chunked_crawl` is, in outline:

```python
def run_chunked_crawl(args, base_args, root, seeds) -> list[Path]:
    store = ChunkStore(args.s3_url_with_credentials) if args.s3_url_with_credentials else None
    for chunk in chunk_seeds(seeds, args.chunk_size):      # content-defined boundaries
        if store and store.is_reusable(chunk):
            store.download(chunk, root)                     # never crawled again
            continue
        if store and store.fetch_for_repair(chunk):
            store.download(chunk, root, complete=False)     # keep its good pages
        pending = chunk_state(root, chunk).get("incomplete_pages")
        for attempt in range(args.chunk_retries + 1):
            code = run_pass(base_args, root, chunk, seeds=pending or chunk.urls)
            pending = find_incomplete_pages(root, chunk)    # from the crawler's own log
            if code == 0 and not pending:
                break
            pending = repair_rounds(base_args, root, chunk, pending)
        if store:
            store.upload(chunk, root, incomplete_pages=pending)
    return find_warc_dirs(root, collection=None)
```

### Scope: this is the second of two issues

The most valuable finding from this work does not need chunking, so it is filed separately:
**a crawl can exit 0 having captured pages incompletely**
(`zimit-partial-capture-repair.md`). That needs no seed list, no flags and no S3, applies to
every recipe including spidering ones, and should land first and independently.

This issue is the rest: crawling a *known seed list* in resumable units, with an optional
cache so a relaunched task does not redo finished work.

### Default: chunk whenever `seed_file` is passed, at 100 seeds per chunk

`seed_file` is itself the signal. Passing it means the operator enumerated the site, which
means they care about completeness and probably have a corpus worth protecting — so the
reliable path should be the default, not an opt-in.

The overhead is small enough that "the site is only 1,000 pages" is not a reason to skip it.
Measured on the 27-chunk Phase 3 run:

| cost | measured | effect |
|---|---|---|
| browser start per chunk | 27 × ~8 s = 216 s | **1.2%** of 17,603 s of crawling |
| shared chrome re-fetched once per chunk | ~68 MiB | **1.3%** of 5.1 GiB of WARCs, and **0%** of the ZIM — `warc2zim` dedups by path |

**~2.5% combined**, against losing an entire 1,000-page crawl to one failure at page 900.
At 100 seeds per chunk that is 10 chunks for a 1,000-page site and 256 for the 25,513-page
English branch; a site with fewer pages than one chunk is a single chunk, i.e. byte-for-byte
today's behaviour.

A `--chunk-size` knob is still worth having, with `0` meaning "never chunk", purely because
these measurements come from one site. It should rarely need setting.

### Two caveats on defaulting it on

**Land the `warc2zim` revisit fix first.** Chunking changes the order WARC records appear in,
and that order is exactly what exposes
[the revisit bug](warc2zim-revisit-resolution.md): a revisit whose target's response comes
later is dropped with only a warning, losing the page. The bug is already reachable by any
multi-worker crawl, but chunking by default would take it from latent to common. These two
issues have a sequencing dependency even though they are otherwise independent.

**The main page's chunk is load-bearing.** `warc2zim` aborts with
`Unable to find WARC record for main page` if `seeds[0]` was not captured — we hit exactly
that error. With chunking, 255 perfect chunks and one missing chunk holding the home page
still yields no ZIM. That argues for treating the main page's chunk as a special case:
verified early, or its seed included in a way that does not depend on one chunk succeeding.

### Getting the seed list in

`seed_file` is **already exposed** to Zimfarm (`offliner-definition.json` uses snake_case:
`seed_file`, `scope_include_rx` and `use_sitemap` are all there). A recipe can set it to a
fixed HTTPS URL today, which also satisfies "no flag value changes between relaunches" — the
URL is stable even as its content is refreshed, and content-defined chunking confines a
refresh to the chunks whose membership actually moved.

The one gap is that the seed file naturally belongs in the **same bucket as the chunk cache**,
which is not public. Two routes are dead ends: `kiwixstorage.allow_public_downloads_on()` is
bucket-wide, so it would expose every chunk WARC, and a presigned URL expires, so the flag
value would have to change between relaunches.

**Proposed: accept a full S3 URL, including host and bucket.**

```
seed_file = https://s3.us-west-1.wasabisys.com/org-kiwix-zimit/chunk-cache/scp-wiki_en_all/seeds.jsonl
```

One form covers both cases:

- **public bucket** — a plain HTTPS GET, exactly what `download_file()` already does, no
  credentials needed and nothing new;
- **private bucket** — when `--s3-url-with-credentials` is also passed *and its endpoint and
  bucket match the seed-file URL*, sign the request with those credentials.

The match condition is the important part, and it is a security property rather than a
convenience: zimit must never send S3 credentials to a host the operator did not configure
them for. Signing only when endpoint **and** bucket agree makes that impossible, and both
path-style (`<endpoint>/<bucket>/<key>`) and virtual-hosted-style
(`<bucket>.<endpoint>/<key>`) URLs should be recognised.

```python
def fetch_seed_file(url: str, dest: Path, s3_url: str | None) -> None:
    """Download the seed list, signing only if it is the configured bucket."""
    bucket_key = _match_configured_bucket(url, s3_url)   # None unless endpoint+bucket agree
    if bucket_key is None:
        download_file(url, dest)                          # existing plain path
        return
    KiwixStorage(s3_url).download_file(bucket_key, dest)
```

No new scheme, no expiry, one stable flag value, and nothing public.

### One opaque field in the seed format

`seed_file` is one URL per line, which cannot carry the per-seed **revision** the cache keys
on — so without it the cache degrades to membership-only plus a TTL, giving up most of the
answer to #333.

The generic fix is one optional field. Let `seed_file` also accept JSONL:

```json
{"url": "https://scp-wiki.wikidot.com/scp-173", "version": "57"}
```

`version` is **opaque** — zimit never interprets it, only folds it into the chunk cache key.
Callers supply whatever their index offers: a sitemap's `lastmod`, a revision count, an ETag,
a content hash, or nothing.

### Flags, and nothing to change between runs

| flag | default | what it does |
|---|---|---|
| `--chunk-size N` | a large value, so small sites are unaffected | seeds per chunk; `0` disables chunking entirely |
| `--s3-url-with-credentials` | unset | the chunk cache, in the form the other openZIM scrapers already use |

Everything else — retries, repair rounds, chunk concurrency — gets a default and no flag,
on the evidence that concurrency above 1 is a false economy (below).

**The same command line must work on every run, with nothing toggled.** That falls out of
the design rather than needing a `--resume`: state is discovered, not declared. A chunk is
crawled only if neither the local working directory nor the bucket already has it, so run 1
crawls everything and run N crawls what is left. There is no flag whose value differs
between the first invocation and the last.

One consequence worth being explicit about: on a Zimfarm worker the container is fresh each
time, so the local working directory is gone and **the S3 cache is the only state that
survives**. For a multi-day crawl it is therefore not optional.

### Keeping site knowledge out of zimit

Chunking wants a narrower scope per chunk — ours follows only *that chunk's* pages' offset
chains, which is what stops a chunk pulling in the chains of pages nobody seeded. But
offset chains are a Wikidot idea, and zimit should not know about them.

A `{seeds}` placeholder in the existing scope regex covers it, substituted per chunk with
that chunk's slugs:

```
--scopeIncludeRx '^https?://scp-wiki\.wikidot\.com/({seeds})/offset/[1-9][0-9]*/?$'
```

The site-specific part stays in the recipe; zimit only does the substitution.

## Observations a maintainer may care about

- **Chunk size in seeds does not bound the work.** Link-following inflates it unpredictably:
  chunks seeded with 28–55 pages crawled 120–141. `maxPageLimit` is a necessary guard rail.
- **WARC volume ≈ 2.8 MB/page** on this site, and the WARC:ZIM ratio rose from 1.10x to 1.66x
  once repair passes started adding records. Both matter for sizing a worker.
- **Independent chunks cost one copy of the shared chrome per chunk**, not per page — so
  chunk independence is affordable, which is what lets an arbitrary subset be reused.
- The bucket **must be mutable**. Object lock refuses the overwrite a re-crawled chunk needs,
  and only on the *second* write — so a locked bucket passes every single-write credential
  check and then fails per chunk, hours in. A `check()` that writes the same key twice catches
  it at startup.

## What I would like guidance on

- Does this belong in `zimit` as a mode, or as a separate scraper (as `sotoki` is to
  StackExchange)? Zimfarm needing one container with one entrypoint argues for zimit.
- Is the S3 chunk cache in scope for zimit, or should it stay in the caller?
- Would you rather see the config-file launch for #436 landed first, independently? It is
  small, useful on its own, and this builds on it.
