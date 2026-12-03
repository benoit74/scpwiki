# SCP Wiki → ZIM: design & phased rollout plan

Status: **draft for review** · Author: benoit74 · Date: 2026-12-03
Rev. 3 — all open questions settled (§8); two flavours (§4.3); fuzzy rules corrected to
python-scraperlib (§4.6).

Targets:

| ZIM request | Site | Lang | Crom base URL |
|---|---|---|---|
| [#402](https://github.com/openzim/zim-requests/issues/402) | `scp-wiki.wikidot.com` | eng | `http://scp-wiki.wikidot.com` |
| [#1829](https://github.com/openzim/zim-requests/issues/1829) | `fondationscp.wikidot.com` | fra | `http://fondationscp.wikidot.com` |
| [#1830](https://github.com/openzim/zim-requests/issues/1830) | `scp-wiki-cn.wikidot.com` | zho | `http://scp-wiki-cn.wikidot.com` |

Baseline tooling: `zimit` 3.2.1-dev0 (`main` @ `e845f3a`, fast-forwarded 2026-12-03),
browsertrix-crawler 1.15.4, `warc2zim` `main` @ `2ab7f0b`.

---

## 1. Why the previous attempts failed

Five years of attempts on #402 are documented in the issue. The 2026-03 run
([pipeline 15b331ce](https://farm.openzim.org/pipeline/15b331ce-963a-4729-b9ab-ed4487059b70))
was the best so far and still did not pass the quality gate. The failures are not one
problem but six, and only the first is really about "the site is big".

### 1.1 ListPages `/offset/N` pages are unreachable by a depth-limited BFS

This is *the* blocking defect — reported for SCP-2998, SCP-4558, SCP-9001, SCP-9003,
SCP-9005, SCP-9008, SCP-9034 and "at least 20 more". In the ZIM those links leave the
archive, which is exactly what defeats the point of the ZIM.

Measured on the live site (2026-12-03):

| Page | HTML size | Offset links found on the base page | Link form |
|---|---|---|---|
| `scp-2998` | 36 KB | `/scp-2998/offset/1` | relative |
| `scp-9003` | 57 KB | `https://scp-wiki.wikidot.com/scp-9003/offset/1` | absolute, canonical host |
| `scp-4558` | 46 KB | `http://www.scp-wiki.net/scp-4558/offset/1` | absolute, **alias host, http** |
| `scp-9001` | 196 KB | `/scp-9001/offset/1` | relative |
| `scp-6000` | 155 KB | `.../offset/1` **and** `.../offset/2` | absolute, canonical host |
| `scp-173` | 32 KB | — | (no ListPages) |

Two structural facts follow:

- **Offsets form a chain, not a fan-out.** `scp-2998` links only to `offset/1`;
  `offset/1` links only to `offset/2`; … up to `offset/9`, which links nowhere.
  (Corrected in Phase 1: offsets ≥10 return 200 with an empty listing and no pager
  link, so they are reachable only by guessing URLs and are not part of the chain.)
  Reaching the end of that chain therefore costs 12 levels of crawl depth *on top of*
  the depth already spent getting from the seed to the article. No global `--depth`
  value makes this work: low values truncate the chains, `-1` makes the crawl explode
  over the whole of Wikidot. `scp-6000` shows the variant where the base page links
  several offsets directly, so the traversal must handle both shapes.
- **Offset links are emitted on alias hosts.** `scp-4558` points at
  `http://www.scp-wiki.net/...`. Against a seed of `https://scp-wiki.wikidot.com` that
  URL is out of scope → never crawled → "external resource" dialog in the ZIM. Alias
  hosts are not redirects either: `https://scpwiki.com/scp-4558` answers **200**
  directly, so the same content is reachable under several hostnames.
  (`https://scp-wiki.net` — apex, no `www` — does not resolve;
  `http://www.scp-wiki.net` 308s to its https form.)

### 1.2 The monolithic crawl is not survivable

Multiple reporters: the crawl "crashes after around 45k pages", enters a "zombie
state", or is cancelled after hours of timeouts. One crawl of ~47k pages against a
host that 503s regularly is a single unit of work with no checkpoint granularity: any
failure costs the entire run, and a run takes days.

### 1.3 Scope leakage dominates the ZIM

From `pyzim-analysis` on the 2026-03 ZIM (28.26 GiB, 157,444 entries), entry counts by
host:

```
www.wikidot.com        30221 (19.2%)   <- Wikidot chrome/karma/avatar endpoints
scp-wiki.wikidot.com   29452 (18.7%)   <- the actual wiki
scp-wiki.wdfiles.com   28128 (17.9%)   <- the wiki's own file store (legitimate)
interwiki.scpwiki.com  21584 (13.7%)   <- one iframe, multiplied by query string
api.crom.avn.sh        21389 (13.6%)   <- search/random backend, useless offline
scp-sandbox-3.wdfiles.com 2890         <- a *draft* wiki
```

and content size by host:

```
scp-wiki.wdfiles.com   12.15 GiB (43%)   legitimate
i.imgur.com             2.69 GiB  (9.5%) third-party media
scp-wiki.wikidot.com    2.33 GiB  (8.3%) legitimate
anchor.fm               2.06 GiB  (7.3%) podcast audio
scp-sandbox-3.wdfiles.com 1.77 GiB (6.3%) draft wiki — should not be here
upload.wikimedia.org    1.36 GiB  (4.8%) third-party media
fondationscp.wdfiles.com  700 MiB  (2.4%) *another branch's* files
scpsandboxcn.wdfiles.com  512 MiB  (1.8%) another draft wiki
```

Two separable problems:

- **Real junk**: draft/sandbox wikis, other branches' file stores, `www.wikidot.com`
  chrome. ~4 GiB and ~33k entries of pure waste.
- **Query-string multiplication**: `interwiki.scpwiki.com` and `api.crom.avn.sh` are
  each *a handful of real resources* turned into 21k entries apiece by per-page query
  strings. That is 43k entries (27% of the ZIM) and 8.9 MiB of entry overhead for
  content that cannot function offline. This is a fuzzy-rule problem, not a crawl
  problem.

### 1.4 Dead UI presented as working

The homepage's "random SCP" and search are Crom-backed. In the ZIM they produce blank
pages (`interwiki.scpwiki.com/interwikiFrame.html?lang=en&community=scp&pagename=...`),
and worse, those blank pages are indexed as front articles.

**Decided (Q4): hide the dead controls** via `--custom-css`, rather than leave them
visibly broken. Shipping controls that do nothing is what the quality gate objects to.

### 1.5 Broken illustration

The favicon renders as a white square in `kiwix-serve`. The 2025 recipe fed a
Wikipedia SVG→PNG thumbnail URL.

### 1.6 Forum not captured

Forum thread pagination is driven by JS click events, and the forum is enormous.

**Decided (Q5): out of scope for now**, to be its own ZIM and its own zim-request. It was
asked for repeatedly on #402 (author notes and lore live there) and observeroftime02
already suggested splitting it out, so this is a deferral, not a refusal.

### Non-issue, to avoid a goose chase

`pyzim-analysis` reports "91.11% of clusters are NONE-compressed", which looks alarming.
It almost certainly is not: 40k+ of the entries are PNG/JPEG/GIF/MP4, i.e. already
compressed payloads that libzim deliberately stores in uncompressed clusters. The check
to run is "does `text/html` live in ZSTD clusters" — if yes, nothing to fix here.

---

## 2. Proposed approach: enumerate first, then crawl in bounded units

The core change is to stop discovering pages by breadth-first link following, and
instead **enumerate the page list up front, then crawl it as a sequence of small,
resumable, tightly-scoped units** — one SCP/tale and its `/offset/N` children at a time.

Link following is not abandoned; it is **demoted to the one job enumeration cannot do**:
walking the offset chains.

### 2.1 Why this fixes each failure above

| Failure | Fix |
|---|---|
| Offset chains truncated (§1.1) | The crawl's include regex matches **only** `/offset/N` URLs. Link-following therefore *only ever* queues offset successors, so `--depth 100` is both safe and cheap: depth is consumed exclusively by chain walking, never by fanning out across the wiki. The pathological case that forced low depth no longer exists. |
| Alias hosts (§1.1) | The include regex and the seed canonicalisation both cover `scpwiki.com`, `www.scpwiki.com`, `www.scp-wiki.net` over http and https. |
| Unsurvivable run (§1.2) | Each unit is a chunk of ~100 pages with its own WARC collection, its own time limit and a manifest entry. A crash, a timeout or a 503 storm costs one chunk, which is retried; the run resumes. |
| Scope leakage (§1.3) | Scope becomes **positive**: we crawl exactly the pages we decided to crawl. Sandbox wikis, other branches and the forum are not reachable by construction, not merely excluded by regex. |
| Losing the machine (§1.2) | Completed chunks live in S3 with content-defined identity, so a dead container resumes from the bucket instead of re-crawling days of work — and an unchanged chunk is never re-crawled at all (§2.5). |
| Progress/observability | `pages done / pages enumerated` is a real fraction, known from minute one, instead of browsertrix's unbounded frontier. |

### 2.2 What stays exactly as it is

Browsertrix scope rules govern **which pages get queued**, not which network requests
get captured. Every resource a page loads — CSS, fonts, images on `*.wdfiles.com`,
embedded media — is written to the WARC regardless of the include regex. So tight page
scoping costs us nothing in fidelity. Blocking a *resource* is a different lever
(`--blockRules`), used deliberately in §4.

And `warc2zim` runs **once**, at the end, over the union of all chunk archive dirs.
It already deduplicates by ZIM path (`converter.py:1082`, first record wins), so
overlapping captures across chunks are harmless at ZIM level.

### 2.3 Architecture

Five stages, each independently runnable and each persisting its output, so any stage can
be re-run without redoing the previous ones. Stage 3 additionally persists each completed
chunk to S3, which is what makes the pipeline survive losing the machine (§2.5).

```
 ┌──────────────┐   seeds.jsonl    ┌──────────┐  manifest.json  ┌──────────┐
 │ 1 enumerate  │ ───────────────► │ 2 chunk  │ ──────────────► │ 3 crawl  │
 │  (Crom API)  │                  │ (content │                 │ (N runs, │
 └──────────────┘                  │ -defined)│                 │  retried)│
                                   └──────────┘                 └──┬────▲──┘
                                                                    │    │
                                                        chunk WARCs │    │ reuse
                                                            + meta  │    │ unchanged
                                                                 ┌──▼────┴──┐
                                                                 │    S3    │
                                                                 │ (durable │
                                                                 │  chunks) │
                                                                 └────┬─────┘
                                   ┌──────────┐                 ┌─────▼────┐
                                   │ 5 report │ ◄────────────── │ 4 build  │
                                   │  (QA)    │      ZIM        │(warc2zim)│
                                   └──────────┘                 └──────────┘
```

**1 — `enumerate`.** Query the Crom GraphQL API for the complete page list of a branch
and write `seeds.jsonl`. Verified working today:

```graphql
{ pages(filter: {anyBaseUrl: "http://scp-wiki.wikidot.com"}, first: 100, after: $cursor) {
    edges { node { url wikidotInfo { title category rating createdAt } } }
    pageInfo { hasNextPage endCursor } } }
```

Cursor pagination works; `rateLimit` shows ~300,000 units remaining per window, so
enumerating ~47k pages at 100/query (≈470 queries) is negligible. `sites` also returns
the full branch list (20 SCP branches + Wanderers' Library + Backrooms + …), which is
how §6 is parameterised. Each record is classified (`scp` / `tale` / `hub` / `goi` /
`guide` / `author` / `fragment` / `admin`) from `wikidotInfo.category` and the slug, and
filtered by the policy in §4. Output is cached on disk and content-addressed, so phases
are reproducible and re-runs are free.

**Result (EN branch, enumerated 2026-12-03): 25,513 pages.** Notably *half* the ~47k
implied by the 2026-03 ZIM's 46,817 `text/html` entries — which independently corroborates
the scope-leakage diagnosis in §1.3: most of that gap was never wiki content.

| Slug shape | Count | | Wikidot category | Count |
|---|---|---|---|---|
| `scp-NNNN` | 10,635 | | `_default` | 21,439 |
| tales / guides / authors | 10,414 | | `fragment` | 2,348 |
| namespaced (`system:`, `admin:`, …) | 4,066 | | `art` | 1,054 |
| hubs | 388 | | `theme` / `component` | 219 / 179 |
| forum | 10 | | `archived` / `unlisted` / `workbench` | 96 / 78 / 27 |

Three things this settles:

- **Zero of the 25,513 URLs contain `/offset/`.** Crom does not index ListPages pagination,
  which is the empirical confirmation of §2.2's central claim: enumeration cannot find the
  offset chains, so link-following is genuinely needed for exactly that and nothing else.
- **Every page has a `revision_count`** (100% coverage; median 14, p95 64, max 7,843). The
  §2.5 staleness policy is therefore viable for the whole corpus, not just part of it.
- The 10,635 `scp-NNNN` pages match the "~10k SCP" figure quoted on #402, and `workbench`
  (27 pages) is the category the 2022 attempt reported wasting time on — now simply excluded
  rather than crawled.

Enumeration cost ~2 rate-limit units per page (≈51k of a ~300k per-window budget), and
takes a few minutes. It is checkpointed and `--resume`able: Crom signals throttling
*inside the GraphQL `errors` array* rather than via an HTTP status, so a naive client treats
it as a fatal query bug — which is exactly how the first run died at 12,700 pages.

*Dependency risk*: Crom is third-party. Mitigation — keep a fallback enumerator reading
Wikidot's own `/system:list-all-pages/p/N`, and have `report` cross-check the ZIM's page
set against both. Crom being merely an *index* (not a content source) means a stale Crom
costs us a few missing/extra pages, not correctness.

**2 — `chunk`.** Split `seeds.jsonl` into chunks of K (default 100) in a **stable,
content-derived order**, so "chunk 7" means the same thing across runs. Write
`manifest.json`: per chunk, its seed list, status (`pending|running|done|failed`),
attempt count, collection dir, page counts, timings, and the crawler exit code.

**3 — `crawl`.** For each `pending` chunk, generate a browsertrix YAML config and
invoke `crawl`. Shape (EN branch):

```yaml
collection: chunk-0007
depth: 100
extraHops: 0
workers: 3
timeLimit: 3600          # hard per-chunk ceiling; a wedged chunk cannot hang the run
scopeType: custom
include:
  - '^https?://(scp-wiki\.wikidot\.com|scpwiki\.com|www\.scpwiki\.com|www\.scp-wiki\.net)/[a-z0-9][a-z0-9:_\-]*/offset/[1-9][0-9]*/?$'
exclude:
  - '/offset/0/?$'        # equivalent to the base page
  - '/forum'
  - '/(system|auth|admin|random):'
  - '/(printer--friendly|norender|code|source|tags|edit)(/|$)'
seeds:
  - https://scp-wiki.wikidot.com/scp-2998
  - ...                   # the chunk's ~100 enumerated pages
```

On a non-zero exit: mark `failed`, record the code, move on; retry failed chunks up to
R times at the end of the pass (Wikidot's 503s are transient). Optional chunk-level
parallelism P, defaulting to 1 — see the politeness note in §5.

**4 — `build`.** One `warc2zim` over all `collections/chunk-*/archive/` dirs, with
`--include-domains`, the favicon fix, custom CSS and ZIM metadata.

**5 — `report`.** The QA stage, §7. This is where most of the review value lives.

### 2.4 Where this lands: upstream zimit, not a fork

**Decided: option A — upstream a chunked mode in `zimit`; keep SCP knowledge out of it.**
An earlier draft of this plan recommended a fork. That was wrong: a fork diverges from
`main` and, more importantly, cannot be deployed on zimfarm as "zimit".

Scrutinising what actually generalises:

| Piece | Generic? | Home |
|---|---|---|
| Chunk a seed list into bounded units; manifest; per-chunk retry; durability; one `warc2zim` at the end | **Yes** — needs zero site knowledge once a seed list exists | `openzim/zimit` |
| Enumerate pages up front instead of BFS | Generic in shape, but **the interface already exists**: `--seedFile` takes a local path *or an HTTP(S) URL*; `--useSitemap` | already in zimit |
| Narrow include regex so a high `--depth` is safe | Generic *idiom*, but it is `--scopeIncludeRx` + `--depth` — configuration, not code | recipe + docs |
| Site profiles (aliases, includes, asset policy, metadata) | Largely **redundant with zimfarm recipes** | dropped |
| `zimlint` link-integrity scan | Fully generic — but it inspects a finished ZIM, not a crawl | standalone QA tool, near `zimcheck` / `pyzim-tools` |
| Alias-host + query-string fuzzy rules | Fully generic | `openzim/python-scraperlib` — **not** warc2zim (§4.6) |
| Crom enumerator, offset regex, host aliases, blocklist | **Irreducibly SCP-specific** | this repo + a recipe |

So the genuinely new generic capability is narrow: **chunk a seed list into bounded units,
make each one durable and independently resumable, and convert once at the end.**

Two open, unanswered zimit issues ask for exactly this:

- [#436 Resume failed browsertrix crawls](https://github.com/openzim/zimit/issues/436) —
  shamela.ws ~500k pages, ubuntuforums ~400k; "we usually set multiple workers (typically
  4) ... but it looks like it comes with a detrimental impact on stability".
- [#333 How to scrape large websites in a reasonable manner](https://github.com/openzim/zimit/issues/333) —
  Gentoo forums 1–6M pages; "complex to run on the Zimfarm"; and asks for caching, with
  "I have no idea how we could implement this". §2.5 is a concrete answer to that.

SCP is the same problem in a smaller, tractable instance — a good forcing function rather
than a special case.

**Division of labour:**

- **`openzim/zimit`** — chunked mode: seed list → content-defined chunks → per-chunk crawl
  with retry → S3 durability → one `warc2zim`. Carries no SCP knowledge.
- **this repo** — the SCP seed-file generator (Crom enumerator, classification, policy),
  the zimfarm recipe flags, and `zimlint` until it finds a better home.
- **`openzim/python-scraperlib`** — alias-host and query-string fuzzy rules (R4, R5, §4.6).

Option B — a separate `wikidot` scraper, as sotoki is to StackExchange — stays the
fallback if chunking turns out to need more site knowledge than a seed file can carry.
Crom indexes 40+ Wikidot wikis, so that is not far-fetched.

Before any of this is built, **R0 must be answered**: browsertrix may already provide the
crash-resume half.

### 2.5 Chunk durability: S3 as the resume substrate

Requirement: completed chunks are uploaded to survivable storage **as they finish**, so a
*totally* dead scraper — crashed container, lost machine, fresh worker — can download them
and resume instead of re-crawling days of work.

This promotes a chunk from a local work unit to **the project's durable artifact**, and it
is what makes a multi-day crawl viable on zimfarm at all.

**The convention already exists — reuse it, don't invent one.** Seven openZIM projects
depend on `kiwixstorage` (ifixit, sotoki, youtube, papers, cms, zimfarm backend + worker).
ifixit's optimization cache is the model: an `--s3-url-with-credentials` CLI argument,
`KiwixStorage(...)`, and crucially `download_matching_fileobj(key, fileobj, meta=...)` /
`upload_fileobj(fileobj, key=..., meta=...)` — where the `meta` match *is* the staleness
check, evaluated server-side.

**Target bucket.** `org-kiwix-zimit` on Wasabi (`s3.us-west-1.wasabisys.com`), passed as a
single `--s3-url-with-credentials` value in the kiwixstorage form
`https://s3.<region>.wasabisys.com/?keyId=<id>&secretAccessKey=<secret>&bucketName=org-kiwix-zimit`.
Credentials are supplied at run time and **must never be written into this repo** — the
form above is a placeholder, and the real value belongs in the zimfarm recipe secret or a
local env var. Chunk retention: **at least one month**, which is what makes cross-run reuse
(#333) real rather than theoretical; the exact lifecycle rule is a bucket-policy decision.

**Object layout.** One object per chunk holding its WARCs, plus its chunk JSON (seed list,
crawler version, timings, per-page outcomes, exit code), keyed by chunk identity and
namespaced by site. The manifest is uploaded too, so a fresh container needs nothing but
the bucket to reconstruct run state.

**Chunk identity must be content-defined. This is the crux.** If boundaries are positional
("pages 601–700 of the enumeration"), one new SCP shifts every later chunk's membership and
invalidates the whole cache on every re-enumeration — the cache would be worthless from the
second run onwards. So:

- order seeds canonically (sorted by URL);
- place boundaries by **content**, e.g. a boundary where `hash(url) % K == 0`
  (content-defined chunking, as rsync and restic do it), so inserting or removing a page
  perturbs exactly **one** chunk;
- identify each chunk by the **hash of its membership**, never by its ordinal.

Re-enumeration then reuses every chunk whose membership did not change.

**Staleness policy — and this is the answer to #333.** Crom's `PageWikidotInfo` exposes
`revisionCount` per page (also `revisions`, `createdAt`), verified 2026-12-03. So a chunk's
reuse key can include a digest of its pages' revision counts: *a chunk is reusable iff its
membership and its pages' revisions are both unchanged.* That turns "most pages are static,
so some caching could definitely help, but I have no idea how we could implement this" into
precise per-page invalidation — for any site whose index exposes a revision or mtime. A TTL
sits behind it as a safety net.

**A useful asymmetry: the `warc2zim` version must not invalidate chunks.** Chunks are raw
captures; conversion happens at build time. So a `warc2zim` fix (R4, R5) can be re-applied
to the entire corpus by re-running stage 4 alone — minutes, not days. The *crawler* version
does invalidate.

**This settles R1.** Cross-chunk deduplication via a shared redis DB makes chunks mutually
dependent: one chunk's WARC may lack an asset that another captured. That is incompatible
with reusing an arbitrary *subset* of chunks from S3 — which is the entire point of the
cache. **Chunk independence now outranks deduplication**, so R1's expected answer becomes
"do not share the DB; let each chunk be self-contained". If duplication proves expensive,
the optimisation is a never-invalidated chunk 0 holding the common chrome plus per-chunk
`blockRules` for those URLs — explicit and auditable, rather than implicit redis state.

**Overhead budget.** Chunking costs some wall-clock time: per-chunk browser startup, and
the shared assets each independent chunk re-fetches (R1). The agreed budget is **up to ~5%
additional run time in exchange for resumability** — a generous ceiling that gives chunk
size K real room to be tuned for retry granularity rather than squeezed for speed (Q8).
Phases 2–3 measure the actual overhead against it.

**Costs to measure (Phase 2).** Upload volume ≈ total WARC volume, which exceeds the final
ZIM size. And note one constraint S3 does *not* remove: stage 4 needs every WARC on local
disk at once, so the build host must still hold the full set. S3 buys durability and
restartability, not a smaller disk.

## 3. Known risks, with the experiment that settles each

Each of these is a question I cannot answer from reading code, so each has a cheap
experiment attached and a named phase.

### R0 — Does browsertrix's existing resume already suffice? **(answered: yes)**

**Answered 2026-12-03: yes, resume works — including after `SIGKILL`.** Full write-up and
reproduction harness in `experiments/r0-savestate/`.

With `--saveState always --saveStateInterval 5`, a crawl hard-killed at 22 of 61 pages left
a usable state snapshot (21 finished + 40 queued). The resumed segment crawled **exactly
the 40 queued pages**, finished `crawled: 61, total: 61, failed: 0`, and one `warc2zim` over
both segments' WARCs produced a ZIM with `article_count: 61` and nothing missing (60/60
pages, 60/60 images, index and stylesheet present).

Four findings that feed back into the design:

1. **The state file is not self-contained when the crawl is launched with CLI flags.** The
   crawler merges state into its *original config* (`crawler.js:2263`:
   `this.origConfig.state = state`); launched from flags, `origConfig` is empty, so the
   saved YAML holds only `state:` — no seeds, no scope. Resuming means replaying every
   original flag *and* passing `--config <state file>`. Since zimit builds a CLI argument
   list in `get_crawler_cmd_line()`, a zimit-driven resume must either replay that list or
   switch to launching the crawler from a generated config file. **The latter is cleaner,
   makes state files self-describing, and is worth doing for #436 on its own.**
2. **State lags capture by about one page, in the safe direction.** 22 captured vs 21
   recorded, so the resume re-crawled the straddling page (~3% overlap here). The error is
   re-capture, never skip, and `warc2zim` dedups by ZIM path so it never reaches the ZIM.
3. **Shared assets cost one copy per segment, not per page** — this is the number R1 needed;
   see R1 below.
4. **The host `zimcheck` gives a false structural failure** on ZIMs written by a newer
   libzim; see §7.2.

**Consequence: chunking still carries its weight, but it now builds on this.** saveState
resumes one frontier and does nothing for positive scope control, per-unit retry, S3
durability, incremental re-crawl, or the offset blocker (§1.1). But the chunk runner should
**use saveState inside each chunk** as a second line of defence, so a chunk that dies
part-way resumes rather than restarts. That makes a larger K viable, because K no longer has
to stay small purely to bound the cost of losing one chunk.

### R1 — Cross-chunk resource deduplication

**Measured 2026-12-03 (R0 harness): an independent chunk re-captures each shared asset
once, not once per page.** The shared stylesheet appeared exactly once per WARC segment
(2 copies for 61 pages), and because each `docker run` gets its own redis, those segments
model independent chunks exactly.

So chunk independence costs *one copy of the shared chrome per chunk* — affordable, and it
means the never-invalidated chunk-0 optimisation is probably unnecessary. Phase 1 still
measures it in bytes against real SCP pages, where the chrome is much heavier than a 60-byte
stylesheet.

Shared CSS/JS/fonts and Wikidot chrome are loaded by *every* page, so the question was
whether that multiplies across ~250 chunks (harmless at ZIM level; **not** harmless on disk
or on S3 upload volume).

There is a native mechanism, documented in zimit's own source at
`src/zimit/zimit.py:993-1000`: browsertrix isolates a crawl **by redis DB, not by
crawlId**, and the set of URLs already written to a WARC is DB-wide — a URL found there is
skipped entirely. Running all chunks against one shared redis DB would therefore capture
each shared asset once.

**Two reasons not to.** First, the same note is why zimit gives its test crawl a dedicated
DB — precisely so the full crawl does not lose records to it. The hazard is specific: a
chunk dying after a URL is marked written but before its record is durably flushed
suppresses that URL for every later chunk, silently. Second and decisive, §2.5: shared
dedup makes chunks mutually dependent, which breaks the arbitrary-subset reuse that S3
durability depends on.

**Expected resolution: no shared DB.** Each chunk self-contained; accept the duplication.
`warc2zim` dedups at ZIM level anyway (`converter.py:1082`, first record wins), so the cost
is disk and upload volume during the run, not ZIM size.

- **Experiment (Phase 1):** quantify what independence costs — run the same 10 seeds as
  (a) 10 one-page chunks with a DB each, (b) 10 one-page chunks sharing a DB, (c) one
  10-page crawl. Compare WARC byte totals, record counts, and the resulting ZIMs
  entry-for-entry. Then kill a chunk mid-page under (b) and check whether its resources
  reappear in the next chunk.
- **Optimisation if (a) is too expensive:** a never-invalidated chunk 0 capturing the
  common chrome, plus per-chunk `blockRules` for those known-static URLs.

### R2 — Offset chain depth cap

`depth: 100` is a guess. A hub with a 500-offset ListPages would be silently truncated —
the exact failure mode we are fixing.

**Experiment (Phase 1–2):** `report` emits the chain-length distribution and
**flags every page whose chain terminated at the depth cap** rather than at a page with
no successor. Any flag is a bug, not a statistic.

### R3 — Per-chunk cost and total size

27 GiB previously, with ~4 GiB of identifiable junk. Whether the cleaned ZIM is 12 GiB
or 22 GiB depends on the third-party media policy (§4.3), which is a product decision.

**Experiment (Phase 2):** measure bytes/page and entries/page on a 100-page stratified
sample, broken down by host, and extrapolate. Decide the media policy on those numbers.

### R4 — Alias-host duplicate content

`scpwiki.com` serves 200s, so the same article can enter the ZIM twice under two hosts.
`warc2zim` dedups by ZIM *path*, and the path includes the host — so it will **not**
collapse them.

**Experiment (Phase 1):** check whether any alias-host entry lands in the ZIM at all. If
yes, the fix is a fuzzy rule in **python-scraperlib** (§4.6) mapping alias hosts onto the
canonical one — a host-canonicalisation rule, patched locally first (Q6). Keeping
offset-chain traversal on canonical hosts where possible (rewriting the URL before
enqueueing) limits the blast radius.

### R5 — Query-string multiplication (§1.3)

43k entries from ~a handful of real resources.

**Decided (Q3): fuzzy-rule, not block.** The interwiki sidebar is a visible UI element, and
discarding 21k entries is the cruder option. The rule lives in python-scraperlib (§4.6);
its `unreplace` only needs to yield a plausible original URL, so the lossiness is not a
problem (§4.6.2).

Phase 1 still renders an affected page both ways, to confirm the collapsed single entry
degrades gracefully rather than breaking the sidebar outright.

### R6 — Politeness vs. throughput

Wikidot 503s and times out under load; a cursory probe of 6 URLs took >120 s. Previous
attempts' 503 storms may well have been self-inflicted. Concurrency is a knob that trades
run duration against failure rate, and we have retries, so we can afford to be slow.
**Phase 3** tunes `workers` × chunk-parallelism against the observed failure rate, and
sets `pageExtraDelay` if needed. Being a good citizen is a hard constraint here, not a
preference.

---

## 4. Scope policy (EN branch; per-profile)

### 4.1 Hosts — pages

- **Canonical**: `scp-wiki.wikidot.com`. All seeds normalised to it (https, no trailing
  slash, lowercase).
- **Aliases accepted for traversal**: `scpwiki.com`, `www.scpwiki.com`,
  `www.scp-wiki.net` (http + https), rewritten to canonical before enqueueing where
  possible (R4).
- **Everything else**: not a page. Never queued.

### 4.2 Hosts — resources to keep

`scp-wiki.wdfiles.com` (the wiki's own file store — 43% of content, legitimate),
`fonts.googleapis.com`, `fonts.gstatic.com`, and the canonical host itself.

### 4.3 Hosts — third-party media: keep all, ship two flavours

**Decided: keep everything by default — fidelity first — and ship two flavours.**

`i.imgur.com` (2.7 GiB), `anchor.fm` (2.1 GiB), `upload.wikimedia.org` (1.4 GiB),
`*.wixmp.com` (655 MiB), `*.media.tumblr.com`, `i.postimg.cc`,
`youtube.fuzzy.replayweb.page` are genuinely embedded in articles, so dropping them
degrades pages. They are also ~7 GiB. Rather than trade one against the other:

| Flavour | Policy | Rough size |
|---|---|---|
| `maxi` | everything, no asset cap | Phase 2 extrapolation (~20+ GiB) |
| `mini` | per-asset size cap (drop single assets over a threshold, which is mostly the audio/video) | Phase 2 extrapolation |

This matches openZIM's existing flavour convention (`maxi` / `mini` / `nopic`), so it
needs no new concepts downstream.

**The decisive point: the second flavour is almost free.** Asset policy is applied at
conversion time, not capture time, so both flavours build from **the same chunks** by
re-running stage 4 alone (§2.5's asymmetry). The marginal cost of a flavour is one
`warc2zim` pass — minutes to hours — not a second crawl. That is a direct dividend of
making chunks the durable artifact.

**Correction (Phase 2): `mini` must be host-based, not size-based.** `warc2zim` has no
per-asset size option — its filters are `--include-domains` (an append-style host
allowlist), `--custom-css` and charset/metadata flags, and nothing size-aware. Nor can the
crawl do it: `sizeLimit` is per-crawl and `blockRules` are URL-based, and filtering at
capture time would destroy the one-chunk-set property that makes the second flavour cheap.

So `mini` is defined by **excluding whole third-party media hosts** via
`--include-domains`, which is available today and fits the data: the ~7 GiB is concentrated
in a handful of hosts (`i.imgur.com`, `anchor.fm`, `upload.wikimedia.org`, `*.wixmp.com`,
tumblr). A true per-asset cap stays an optional `warc2zim` enhancement, worth proposing only
if the host-level cut proves too blunt — Phase 2's asset-size distribution is what decides.

Phase 2 sets the cap threshold from the measured per-asset size distribution, and
confirms the two-flavour build works off one chunk set before the full run commits to it.

### 4.4 Blocked outright

- **Draft/sandbox wikis**: `scp-sandbox-3.*`, `scpsandboxcn.*`, `scpdsandbox.*`,
  `scpsandbox2.*`, `scp-yerko-6.*`, `smlt.*` — ~2.5 GiB, not publishable content.
- **Other branches**: every other `*.wikidot.com` / `*.wdfiles.com` branch host
  (`fondationscp.wdfiles.com` alone was 700 MiB in the EN ZIM). Each branch gets its own
  ZIM.
- **Wikidot chrome**: `www.wikidot.com` — 30k entries, 19% of all entries, no reader value.
- **Offline-impossible backends**: `api.crom.avn.sh`, `interwiki.scpwiki.com`
  — *pending the render check in R5*.
- **Ads/analytics** (from #402 and zimit's own blocklist): `s.nitropay.com`,
  `tracker.nitropay.com`, `consent.nit.ro`, `btloader.com`, `ad-delivery.net`,
  `ad.doubleclick.net`, `stats.g.doubleclick.net`.
- **Path patterns**: `/forum*`, `/system:*`, `/auth:*`, `/admin:*`, `/random:*`,
  `*/printer--friendly/*`, `*/norender/*`, `*/code/*`, `*/source/*`, `*/edit/*`,
  `*/offset/0`.

### 4.5 Licensing

CC BY-SA 3.0. The historical SCP-173 image concern is resolved — the non-CC image was
removed from the site (#402, Kufat 2025-02-27), so no exclusion is needed. Worth a
re-check at Phase 4 against `scp-wiki.wikidot.com/licensing-guide`.

---

### 4.6 Fuzzy rules: where they live

**Correction to an earlier draft:** fuzzy rules are **not** in warc2zim. They live in
`openzim/python-scraperlib`:

- source of truth: `rules/rules.yaml`
- generated artifacts (do not edit): `src/zimscraperlib/rewriting/rules.py` and
  `tests/rewriting/test_fuzzy_rules.py`, both written by `rules/generate_rules.py`

Three things to know, and one non-issue:

1. **Each entry carries** `name`, `pattern`, `replace`, `unreplace_pattern`, `unreplace`
   and a list of `tests` (`raw_url` → `fuzzified_url` → `defuzzified_url`). The tests are
   the real authoring work; the generator turns them into
   `tests/rewriting/test_fuzzy_rules.py`.
2. **Non-issue: the reverse direction.** `unreplace` only has to hand JS a *plausible*
   original URL — the file's own header says "plausible (not necessarily exact)" — for the
   case where page JS wants to do something with the pre-rewrite URL. Destroying
   information is fine, and for the interwiki/Crom collapse the page JS almost certainly
   does not care about the original URL at all. So our rules need an ordinary lossy
   `unreplace` (reusing a canonical representative for whatever the forward rule
   discarded), not the never-matching `(?!)` idiom — that one is for rules like
   `trim_digits_only` which have no host to fall back on. An earlier draft of this section
   overstated this as a design constraint; it isn't one.
3. **The rules are global.** `FUZZY_RULES` applies to every scraper's ZIM, not just ours.
   There is precedent for site-specific entries (`cheatography_com`, `iranwire`,
   `lesbases.anct.gouv.fr`), so this is acceptable — but the alias-host rewrite
   (`scpwiki.com` → `scp-wiki.wikidot.com`, R4) is a *host canonicalisation*, a different
   animal from the query-collapse rules, and should be proposed as such rather than
   smuggled in.
4. **`rules.yaml` is manually synced from upstream wabac.js** (currently release 2.28.0,
   commit of 2026-11-17) and "should be updated at every release of scraperlib". A local
   patch therefore has to be rebased at each scraperlib release until it lands upstream.

**Approach (per Q6): patch scraperlib locally while the design settles**, run the
experiments against the local build, and only then propose upstream with tests. Because a
conversion-time fix never invalidates chunks (§2.5), rule iteration is cheap: change the
rule, re-run stage 4, re-measure. No re-crawling.

## 5. Phased rollout

Each phase ends with a ZIM for you to hand me for review, and has explicit exit criteria.
No phase advances on "looks fine" — only on its criteria.

### Phase 0 — Groundwork (no ZIM)

**Status 2026-12-03: complete, except the S3 round trip, which needs credentials.**

Fork-free: a branch on `openzim/zimit` for the chunked mode, and this repo for the SCP
parts (§2.4). Implement `enumerate` + `chunk` + the S3 layer + the `report` skeleton, and
**build `zimlint`** (§7.1). Produce `seeds.jsonl` for the EN branch, the real page count,
the category breakdown, and the chunk manifest.

Exit criteria:
1. ~~**R0 answered first**~~ — **done: yes, resume works, including after SIGKILL** (§3 R0,
   `experiments/r0-savestate/`). Chunking builds on it: saveState runs *inside* each chunk.
2. ~~Page count and classification published~~ — **done: 25,513 pages** (§2.3).
3. ~~`zimlint` validated against the 2026-03 ZIM~~ — **done, with a substituted ground
   truth**: that ZIM no longer exists anywhere, so validation uses a deliberately truncated
   synthetic ZIM, which measures precision as well as recall (§7.1). Real-content
   validation moves to Phase 1.
4. ~~**Content-defined chunk boundaries proven stable**~~ — **done**: inserting a page
   leaves 201 of 202 chunks reusable (exactly one changed); a revision bump invalidates
   exactly one chunk and moves no chunk identity. Locked in `tests/test_chunk.py`, including
   that boundaries ignore enumeration order.
5. **S3 round trip** — code and keying done (`src/scpwiki/chunkstore.py`,
   `tests/test_chunkstore.py`); the live round trip is **still pending credentials** and is
   a Phase 2 exit criterion anyway.

### Phase 1 — 10 pages: prove the mechanism

**Status 2026-12-03: run and reviewed — the mechanism works.** Full write-up in
`experiments/phase1/FINDINGS.md`. 10 seeds → 37 pages → 38 MB ZIM.

Minutes per run, so iterate freely. Test set chosen from measured evidence (§1.1), one
page per failure mode:

| Page | Why it is in the set | Phase 1 result |
|---|---|---|
| `scp-173` | **Baseline simple page.** No ListPages. | renders fully |
| `scp-2998` | Long offset **chain**, **relative** link form | offsets 1–9, complete |
| `scp-9003` | Offset link, **absolute canonical-host** form | offsets 1–2, complete |
| `scp-4558` | Offset link on **alias host over http** — the §1.1 alias bug | offsets 1–5, complete but stored under alias hosts (R4) |
| `scp-6000` | Base page links **two** offsets directly — pager, not chain | offsets 1–4, complete |
| `scp-9001` | 196 KB HTML, 5 iframes, offset chain | offset 1, complete |
| `scp-001` | Multi-proposal **hub** | renders fully |
| `scp-3999` | Heavy custom CSS/JS theming | renders fully |
| `scp-series` | **ListPages index** page | renders fully |
| `we-need-to-talk-about-fifty-five` | Tale: different template | renders fully |

Exit criteria:
1. ~~Every offset chain complete, none depth-capped~~ — **met.** All 5 chains contiguous
   with no gaps; each chain's last page re-fetched live to confirm it ends naturally
   rather than at the depth cap.
2. ~~**Zero** internal links resolving outside the ZIM~~ — **criterion was ill-posed and
   has been replaced.** For a 10-page subset, 4,755 of 7,159 links legitimately point at
   the other 25,503 pages. zimlint now splits escaped links into *target present*
   (always a bug — **0 found**), *alias host, path present canonically* (the R4 bug —
   **30 found**) and *target absent* (expected for a subset). The original wording is
   correct only for Phase 4.
3. ~~Each page renders equivalently to live~~ — **met**, by resolving every stylesheet,
   script, image and iframe against the ZIM: 100% present on all 10 pages, including the
   interwiki sidebar and Wikidot's `styleFrame` theme iframes.
4. ~~R1 answered~~ — **answered in Phase 0** by direct measurement; chunks stay
   independent.
5. ~~R5 answered~~ — **answered, better than hoped.** All ten `interwikiFrame` URLs share
   one payload digest, so a fuzzy rule dropping `pagename` collapses ~25.5k entries into
   one with zero content loss (§4.6).

**New defect found, and it is the biggest cheap win on size: ad/tracking payload is 21.2%
of the ZIM** (11.55 of 54.5 MB), and zimit's `/etc/hosts` blocklist does not catch it —
`srv.scalibur.io` alone is 12.9%. Carried into Phase 2.

**Also open:** `zimcheck` fails on dangling internal links — uncaptured Apple touch icons,
a trailing-slash mismatch on `..` links, and 207 author-avatar refs on the
`www.wikidot.com` host that §4.4 slates for blocking.

### Phase 2 — 100 pages: calibrate cost and scope

Stratified sample from `seeds.jsonl`: SCP series I–VIII, tales, hubs, GOI formats, art
pages, guides, plus every page Phase 1 flagged. First run with real chunking (K≈20 → ~5
chunks) so resume, retry and the S3 round trip are all exercised.

Exit criteria:
1. Phase 1 criteria still hold at 100 pages.
2. Bytes/page and entries/page measured **per host**; total-ZIM extrapolation published.
3. Entry count by host is clean — nothing from §4.4 present.
4. **`mini` cap threshold set** from the measured per-asset size distribution, and the
   **two-flavour build proven off one chunk set** — `maxi` and `mini` from the same
   WARCs by two stage-4 passes (§4.3). Both flavours' full-run sizes extrapolated.
5. **Chunk resume demonstrated locally**: kill the run mid-chunk, restart, byte-identical ZIM.
6. **S3 round trip demonstrated**: chunks upload as they complete; then wipe the working
   directory entirely and resume from the bucket alone, producing the same ZIM. This is the
   "scraper completely failed" scenario and it must be tested while it is cheap to test.
7. **Chunk reuse demonstrated**: re-run with no site changes → every chunk served from
   cache, near-zero crawling. Then bump one page's revision and confirm exactly one chunk
   re-crawls (§2.5 staleness policy).
8. WARC volume vs. ZIM size ratio measured, so Phase 4's disk and bucket budget is known.
9. First `zimcheck -A` pass; favicon verified in `kiwix-serve`.

### Phase 3 — 1000 pages: operational realism

K=100 → ~10 chunks, chunk parallelism enabled. This phase validates the *process* more
than the output.

Exit criteria:
1. Phase 2 criteria hold at 1000 pages.
2. Chunk failure rate and retry success measured against concurrency; politeness settings
   fixed for Phase 4 (R6).
3. `warc2zim` runtime and **peak memory** on ~10× the WARC volume measured and extrapolated
   to the full set — the full-branch build must be known to fit in the worker's RAM *before*
   Phase 4 spends days crawling.
4. **Hard-kill recovery on a different host**: destroy the machine state mid-run and resume
   on a fresh container with only the bucket URL. Phase 4 depends on this working, and
   Phase 4 is where it would otherwise first be discovered not to.
5. Chain-length distribution over 1000 pages; outliers inspected individually.
6. No regression in link integrity vs. Phase 2.

### Phase 4 — Full EN branch

**25,513 pages** (Phase 0, enumerated 2026-12-03 — see §2.3). Expect multiple days. Must
be restartable across machine reboots.

Exit criteria — the quality gate as stated on #402 (benoit74, 2026-03-09):
1. **Illustration fixed** (§1.5).
2. **Random-article and search** no longer "just not usable" — either working offline or
   cleanly removed, with no blank pages indexed as front articles (§1.4, Q4).
3. **SCP-4558 and every page of the like** complete, proven mechanically by `zimlint`
   across all 25.5k pages, not by sampling.
4. **Both flavours** built from one chunk set, and size explained: a byte budget by host
   and mimetype that accounts for the total,
   with no unexplained GiB. (The 2.7 MiB/SCP of the previous attempt was never explained;
   this time it must be.)
5. `zimcheck -A` clean.

### Phase 5 — Friends (FR, ZH-CN)

Re-run Phases 1→4 compressed, driven only by new site profiles: `fondationscp.wikidot.com`
(#1829) and `scp-wiki-cn.wikidot.com` (#1830). **If a code change is needed for either
branch, the profile abstraction failed** and that is the finding.

Two known CN-specific items from #402 (MCSeekeri): SVG pages (`cat-svg`) and MathJax
pages (`agnostic`) render incorrectly. Neither is an offset problem; both need a Phase 5
render check of their own. None of the 13 probed EN pages used MathJax, so this is
plausibly CN/FR-specific.

Crom indexes 20 SCP branches plus Wanderers' Library and Backrooms. Once the profile
abstraction holds for three, the rest are configuration — worth raising with Popolechien
as a follow-up, not scope here.

---

## 6. What runs where

Each phase is `enumerate → chunk → crawl* → build → report`, resumable at any stage, with
completed chunks persisted to S3 as they finish (§2.5).

Two constraints that do not go away:

- **Local disk at build time.** Stage 4 needs every WARC present simultaneously, and the
  WARC set is larger than the final ZIM. S3 gives durability and restartability, not a
  smaller disk. Phase 2 measures the ratio so Phase 4's host can be sized before it starts.
- **Bucket budget.** Upload volume ≈ total WARC volume, plus whatever retention we keep for
  cross-run reuse. Needs a retention policy (Q7).

Phases 0–3 run locally. Phase 4 is a candidate for a dedicated worker given the multi-day
runtime — and is the reason §2.5 exists.

## 7. Review protocol (between every run)

What I will do each time you hand me a ZIM. Mechanical first, eyeballs last — the
previous attempts were reviewed by clicking around, which is how "links go out to
wikidot" survived several rounds.

### 7.1 `zimlint` — link integrity scan (build this in Phase 0)

The single most valuable tool here, because it mechanically detects *exactly* the defect
that killed every previous attempt. For every HTML entry in the ZIM: extract every
`href`/`src`, resolve it against the ZIM's own entry paths, and report the share that
does not resolve, grouped by target host and by source page.

**Built and validated 2026-12-03** — `experiments/zimlint-validation/`.

The intended ground truth, the 2026-03 ZIM, **no longer exists**: `.hidden/dev/` 404s for
both the file and the directory, and neither Kiwix catalog lists an SCP entry. The
substitute is stronger: a ZIM built from the R0 synthetic site with `--pageLimit 21`, so the
index links 60 pages while only 20 are captured, making *precision* measurable too and not
just recall. Result: 40 flagged, zero false negatives, zero false positives; the complete
ZIM stays clean at 363 links checked.

Validating the reviewer before trusting it was not ceremony — the exercise found two bugs
in it, both in the detection paths: a port in the host comparison hid every escaped link,
and `_resolve` handed a `zim://` base to `urljoin`, which only resolves schemes it knows, so
the dangling detector was dead code. A positive-only test would have reported a clean bill
of health for a ZIM missing two thirds of its pages.

**Behavioural finding:** warc2zim leaves an uncaptured in-scope link **absolute**, rather
than rewriting it to a dangling relative path. So *escaped* is the primary detector, and it
is precisely the symptom reported on #402 ("the main meat still links out to the internet");
*dangling* remains a secondary check.

Real-content validation moves to Phase 1, over a ZIM of 10 real SCP pages with known chains.

Second mode: given `seeds.jsonl`, assert for each seed that offsets 1..N are all
present, and flag chains that stopped at the depth cap (R2).

### 7.2 Standard checks

- `zimcheck -A`, run from `ghcr.io/openzim/zim-tools:latest` — **not** the host binary.
  Host zim-tools 3.5.0 (libzim 9.2.3) reports a bogus
  `Full Title index table outside … structure is invalid` on ZIMs written by python-libzim
  3.13.1, including on unrelated independently-built ZIMs; zimcheck 3.8.0 passes them
  (R0 finding 4).
- entries + bytes by mimetype and **by host** (the §1.3 table, re-derived each run) —
  any host from §4.4 appearing is a regression
- front-article count and a sample (catches §1.4)
- cluster compression sanity: confirm `text/html` is in ZSTD clusters (the §1 non-issue)
- favicon rendered in `kiwix-serve`
- bytes/page vs. the previous phase — a jump is a scope leak

### 7.3 Render checks

`kiwix-serve` + screenshots of the Phase 1 set plus a random sample, diffed against the
live pages. Every finding gets filed as a named defect against the phase, so Phase N+1
has explicit regression tests rather than a vibe.

---

## 8. Decisions

All questions from rev. 2 are now settled. Recorded here because several of them
constrain the implementation, not just the output.

| # | Decision | Consequence |
|---|---|---|
| Q1 | **Option A** — chunked mode upstream in zimit; SCP knowledge in this repo | §2.4 |
| Q2 | **Keep all media; ship two flavours** (`maxi` = everything, `mini` = per-asset cap) | §4.3 — second flavour is one extra stage-4 pass, no extra crawl |
| Q3 | **Fuzzy-rule** the interwiki/Crom query multiplication, don't block the hosts | §4.6, R5 |
| Q4 | **Hide** the dead random/search controls via `--custom-css` | §1.4 |
| Q5 | **Forum out of scope** for now; separate ZIM, separate zim-request | §1.6 |
| Q6 | **Patch python-scraperlib locally** while the design settles; experiments run locally | §4.6 — and fuzzy rules are in scraperlib, *not* warc2zim |
| Q7 | **`org-kiwix-zimit` on Wasabi**, credentials at run time only; chunks live ≥ 1 month | §2.5 |
| Q8 | **K tunable; up to ~5% run-time overhead is acceptable** for resumability | §2.5 — tune K for retry granularity, not speed |
| Q9 | **Host decided after Phase 2's size estimate** | §6 |

Remaining unknowns are now measurements rather than decisions, each owned by a phase:

- **R0** — does browsertrix's existing `--saveState` already resume? (Phase 0, gates all
  chunking work)
- **R1** — what chunk independence actually costs in bytes and time (Phase 1)
- **R2** — the offset chain-length distribution, and whether any chain hits the depth cap
  (Phases 1–3)
- **R3** — bytes/page per host, hence both flavours' sizes and the `mini` cap threshold
  (Phase 2)
- **R6** — the concurrency/failure-rate curve against a fragile host (Phase 3)
- **Disk and RAM** for the full-branch build, hence Q9's host (Phases 2–3)

## 9. Immediate next steps

Nothing is blocked on a decision any more. Phase 0, in order:

1. **Answer R0** — whether browsertrix's `--saveState` / `--restartsOnError` already
   resumes an interrupted crawl. No chunking code before this; the chunking layer must
   build on it rather than duplicate it.
2. **`enumerate` the EN branch** via Crom → `seeds.jsonl`, with the real page count and
   category breakdown.
3. **Prove content-defined chunk stability** — inject a synthetic page, re-chunk, exactly
   one chunk's membership may change (§2.5). If more do, the S3 cache is worthless.
4. **Wire the S3 layer** on `kiwixstorage`, credentials from env.
5. **Build `zimlint`** and validate it against the 2026-03 ZIM's known defects (§7.1).

Then Phase 1: the 10-page run, and I review the ZIM.
