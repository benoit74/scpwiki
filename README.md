# scpwiki

Tooling and findings for making a ZIM of the [SCP Foundation wiki](https://scp-wiki.wikidot.com/)
and its sibling branches.

Open requests: [#402](https://github.com/openzim/zim-requests/issues/402) (English),
[#1829](https://github.com/openzim/zim-requests/issues/1829) (French),
[#1830](https://github.com/openzim/zim-requests/issues/1830) (Chinese).

## Why this exists

Five years of `zimit` attempts on #402 produced ZIMs that did not pass Kiwix's quality
gate. The headline defect: links into Wikidot's ListPages pagination — `/scp-2998/offset/1`
and friends — left the archive, because those pages form a *chain* (each links only to its
successor) that no single `--depth` value can reach without the crawl exploding. See
[`docs/design.md`](docs/design.md) §1 for the full post-mortem, including the scope leakage
that made the 2026-03 attempt 28 GiB.

## Approach

Enumerate the page list up front, then crawl it in bounded, resumable chunks, with
link-following restricted to the one thing enumeration cannot see:

- **enumerate** page URLs from the [Crom](https://crom.avn.sh) GraphQL API (25,513 pages for
  the English branch, none of them `/offset/` URLs — hence the restriction below)
- **chunk** them on content-defined boundaries, so adding a page perturbs one chunk rather
  than every later one
- **crawl** each chunk with an include regex matching *only* `/offset/N` URLs, which makes a
  high `--depth` safe: depth is spent walking offset chains and can never fan out
- **repair** any page the crawler captured partially, in place, before banking the chunk
- **cache** finished chunks in S3, so a dead scraper resumes from the bucket and an unchanged
  chunk is never re-crawled
- **convert** once at the end with `warc2zim`, then **report** and lint the result

The chunking mechanism carries no SCP knowledge and is a candidate answer to
[zimit#436](https://github.com/openzim/zimit/issues/436) and
[zimit#333](https://github.com/openzim/zimit/issues/333); the SCP specifics live in
`src/scpwiki/profile.py`.

## Layout

| path | what |
|---|---|
| `docs/design.md` | the plan, the root-cause analysis, and every decision with its evidence |
| `src/scpwiki/` | enumerator, chunker, chunk store, crawl config, runner, reporter, and `zimlint` for the two checks `zimcheck` cannot do |
| `experiments/` | each phase's findings, with a `run.sh` that reproduces it |
| `tests/` | unit tests, including the properties the S3 cache depends on |

## Status

| phase | state |
|---|---|
| 0 — groundwork | done: enumeration, content-defined chunking, `zimlint`, S3 layer |
| 1 — 10 pages | done: all five offset chains captured complete |
| 2 — 100 pages | done: ads 21.2% → 0% of bytes, 0 link defects, S3 round trip verified |
| 3 — 1,000 pages | done: 27/27 chunks, 0 gaps in offset chains, 36.6 GiB projected for the full branch |
| 4 — full branch | not started |
| 5 — FR and CN | not started |

## Upstream work this produced

Found while building it, and fixed on local branches pending upstreaming:

- **`warc2zim`**: revisit records whose target's response appears later in the WARC were
  dropped with only a warning, silently losing pages. With more than one worker each writes
  its own WARC file, so the dedup index can outrun the flush. Fixed by recording response
  locations in the existing pre-pass.
- **`warc2zim`**: `resolve_revisit_payload` could loop forever when normalisation collapsed
  two URLs onto one ZIM path — reachable from percent-encoding alone.
- **`python-scraperlib`**: fuzzy rules canonicalising the wiki's alias hosts, and collapsing
  the interwiki sidebar's per-page query (one identical payload stored once per wiki page —
  21,584 entries in the 2026-03 ZIM).

## Running it

Needs Docker, `uv`, and a `zimit` image. Each phase's `experiments/*/run.sh` is the entry
point. The S3 URL carries its secret key in the query string, so it is only ever read from a
file: `--s3-url-file ~/.config/scpwiki-s3-url`, never passed as a value.
