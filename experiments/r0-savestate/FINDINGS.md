# R0 — Does browsertrix's existing resume already suffice?

Run 2026-12-03 · crawler 1.15.4 + warc2zim via `local-zimit-proc:latest` (zimit 3.2.1-dev0)

## Question

`docs/design.md` §3 R0: browsertrix exposes `--saveState`, `--saveStateInterval`,
`--saveStateHistory` and `--restartsOnError`, and zimit passes all four through but never
drives a restart (zimit #436). Does that machinery already resume an interrupted crawl? If
it does, the chunking layer must build on it rather than duplicate it.

## Method

A synthetic site (`make_site.py`): 60 pages + index, each page carrying a unique image and
linking one shared stylesheet, served with a 0.4 s per-request delay so the interrupt point
is controllable. Synthetic rather than scp-wiki so every expected entry is known up front
and there are no politeness concerns.

1. Crawl with `--saveState always --saveStateInterval 5 --workers 1`.
2. **`docker kill --signal=KILL`** at ~20 pages — the harsh case, a crash rather than a
   graceful stop, since `--saveState partial` (the default) would save nothing here.
3. Resume, passing the newest state YAML as `--config` alongside the original flags.
4. Run one `warc2zim` over both segments' WARCs and verify the ZIM exhaustively.

## Answer: yes — resume works, including after SIGKILL

| Observation | Value |
|---|---|
| Pages captured before kill | 22 |
| URLs in the last periodic state snapshot | 21 finished + 40 queued = 61 |
| Pages crawled by the resumed segment | 40 (exactly the queued remainder) |
| Resumed segment exit | `crawled: 61, total: 61, pending: 0, failed: 0`, exit 0 |
| ZIM `article_count` | 61 |
| Pages / images present in ZIM | 60/60 and 60/60, plus index + css, **nothing missing** |

Mechanism: state is written to `collections/<name>/crawls/<ts>-<host>-<name>.yaml` holding
`finished`, `queued`, `pending`, `failed`, `errors`, `excluded`, `sitemapDone`,
`extraSeeds`. It is consumed at `crawler.js:242` — `crawlState.load(this.params.state, …)`.

## Four findings that change the design

### 1. The state file is NOT self-contained when the crawl is launched with CLI flags

The crawler merges state into its *original config* (`crawler.js:2263`:
`this.origConfig.state = state`). Launched with CLI flags, `origConfig` is empty, so the
saved YAML contains **only** `state:` — no seeds, no scope, no limits. Resuming therefore
means re-supplying every original flag *and* pointing `--config` at the state file.

**Directly actionable for zimit:** `get_crawler_cmd_line()` builds a CLI argument list, so
a zimit-driven resume must either replay the whole argument list or switch to launching the
crawler from a generated config file. The latter is cleaner and makes state files
self-describing — worth doing for #436 regardless of chunking.

### 2. State lags capture by about one page, in the safe direction

22 pages were captured but only 21 appear in the last snapshot, so the resume re-crawled
the straddling page: 63 HTML responses across both WARCs for 61 unique pages, ~3% overlap
at this interrupt point. The error is *re-capture*, never *skip*, which is the direction we
can tolerate — and `warc2zim` dedups by ZIM path anyway, so the overlap never reaches the
ZIM.

### 3. Shared assets cost one copy per *segment*, not per page — R1 is cheap

The shared stylesheet appears exactly **once per WARC segment** (1 + 1 = 2 copies for 61
pages). Each `docker run` gets its own redis, so this models independent chunks exactly:

> an independent chunk re-captures each shared asset once, not once per page

That is the number R1 needed. Chunk independence costs *one copy of the shared chrome per
chunk*, so the "no shared redis DB" resolution (§2.5) is affordable, and the never-invalidated
chunk-0 optimisation is probably unnecessary. Phase 1 still measures it in bytes on real
SCP pages.

### 4. Tooling gotcha: the host zimcheck gives a false failure

Host `zimcheck` (zim-tools 3.5.0, libzim 9.2.3) reports
`Full Title index table outside (or not fully inside) ZIM file → ZIM file's low level
structure is invalid` on our ZIM — **and on an unrelated, independently built 2026-11 ZIM
too**. `zimcheck` 3.8.0 from `ghcr.io/openzim/zim-tools:latest` passes our ZIM
(`Overall Test Status: Pass`), and both `zimdump` and python-libzim 3.13.1 read it fine
with valid title and fulltext indexes. So it is a reader-version artifact, not corruption.

**The review protocol (§7.2) must run zimcheck from the containerised zim-tools**, or every
run will open with a spurious structural failure.

## Consequence for the plan

saveState resumes *one frontier*. It gives us nothing for positive scope control, per-unit
retry, S3 durability, incremental re-crawl, or the offset blocker (§1.1) — so chunking
still carries its weight. But it is a real, working primitive, and the chunking layer
should **use saveState inside each chunk** as a second line of defence: a chunk that dies
part-way resumes instead of restarting. That makes a larger K viable, since K no longer has
to be small purely to bound the cost of losing a chunk.

## Reproducing

    experiments/r0-savestate/run.sh
