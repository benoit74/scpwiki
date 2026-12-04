# Running Phase 4 on the Zimfarm

Notes toward running the full-branch crawl on Zimfarm rather than a personal server.

## Not a blocker after all: zimit already runs the crawler as a subprocess

**Correction.** This file previously called the sibling-container problem a blocker for
Zimfarm. It is not, for zimit: `zimit.py:1169` already invokes the crawler with
`subprocess.run(crawler_args)` inside its own image. There is nothing to port.

The problem is confined to *this repo's* prototype runner, which shells out to `docker run`
per chunk because it orchestrates from the host. Moving the logic into zimit removes it by
construction.

## The prototype's own container problem

`src/scpwiki/runner.py` crawls each chunk with `docker run … crawl`, because it
orchestrates from the host. **Inside a Zimfarm task that cannot work**: the scraper *is*
the container, and it has no docker socket to spawn siblings.

The port is small, though, because `zimit` already does the right thing — it invokes the
crawler as a plain subprocess inside its own image (`subprocess.run(["crawl", …])`). So
the runner needs a mode that calls `crawl` directly instead of wrapping it in
`docker run`, selected by a flag or by detecting that `crawl` is on `PATH`. Everything
else — chunking, repair detection, the manifest, the S3 cache — is independent of how the
crawler is launched.

This is worth doing regardless of Zimfarm: it removes a dependency on the host's docker
and makes the chunked mode something `zimit` could absorb (see
`docs/upstream/zimit-chunked-mode.md`).

## Sizing, from measured numbers

| | measured | extrapolated to 25,513 pages |
|---|---|---|
| ZIM content | 1.75 MiB/page | **~42 GiB** |
| WARC volume | 2.84 MiB/page | **~71 GiB** |
| entries | 14.7/page | ~374k |

Both the WARCs and the ZIM must exist at once for the final conversion, so the worker
needs **~115 GiB of working disk**, plus headroom. The S3 cache does not reduce this: it
buys durability and restartability, not a smaller disk, since the conversion still reads
every WARC locally.

`warc2zim` peak memory on the 1,000-page WARC set is the other number that gates this,
and Phase 3 measures it — the pre-pass fix in
`docs/upstream/warc2zim-revisit-resolution.md` buffers a location per response, so memory
scales with response count and the full branch is ~10× what Phase 3 shows.

## Time, and why chunk durability is what makes it viable

Observed throughput at 3 chunks × 2 workers: ~11 s per *seed* page, but link-following
inflates a chunk 3–5× (chunks seeded with 28–55 pages crawled 120–141), so the real figure
is per *crawled* page. Phase 3's wall-clock will give the honest rate.

A full-branch crawl is therefore measured in days, which is longer than a Zimfarm task
should hold a worker. That is exactly what the chunk cache is for: a task that is cancelled
or times out loses nothing, and the next run restores every completed chunk from S3 and
continues. Phase 2 verified this end to end — wiped the working directory, re-ran, and 8/8
chunks came back, 2 from cache and 6 fetched and repaired.

**Open question for the Zimfarm side:** is a recipe allowed to be re-run repeatedly until
it converges, or does a task have to complete in one go? If the latter, the full branch may
need splitting into several recipes by seed range, each with its own ZIM — which conflicts
with wanting one ZIM per branch.

## Configuration

- **S3 credentials** come from a Zimfarm secret, and the URL carries the secret key in its
  query string. `read_s3_url()` takes a file path or `SCPWIKI_S3_URL`, never a CLI value, so
  it does not reach the process list or a log. Credential errors are re-raised redacted.
- **The bucket must be mutable** (object lock breaks chunk overwrite — see the findings),
  and `check()` now proves that with a double write at startup.
- **New flags** would need adding to `zimit`'s `offliner-definition.json` if this lands as
  a zimit mode: `--target`, `--parallel`, `--repair-rounds`, `--fail-on-incomplete`,
  `--s3-url-file`.
- **`--fail-on-incomplete` should be on** for a production run: ~80% of chunks have at least
  one partially captured page, and shipping a ZIM with known gaps is what the quality gate
  objects to.

## The Phase 4 seed list, as uploaded

Built 2026-12-04 from the Crom API and uploaded to the zimit chunk bucket. The file is
**not** under the chunk cache prefix: a lifecycle rule expiring cached chunks must not take
the seed list with it.

```
s3://org-kiwix-dev-zimitchunks/seeds/scp-wiki-en.jsonl
```

25,525 lines, 1.87 MB, JSONL in the form zimit's `parse_seed_file()` reads:

```json
{"url": "https://scp-wiki.wikidot.com/", "version": "291"}
```

Three things were done to Crom's output, each of which matters:

- **`https://`, not the `http://` Crom returns.** The site answers `308` on http, so the
  original URLs would have cost 25,525 redirects before a single page was served. ZIM paths
  drop the scheme, so nothing downstream changes.
- **The wiki front page is first.** zimit passes `seeds[0]` to warc2zim as `--url`, which
  makes it the ZIM's main page ; Crom's output is alphabetical, so unsorted the main page
  would have been `001-blank-i`, an SCP proposal. The front page is served with `200` both
  at `/` and at `/main`, and in-page links use both, so both are in the list with `/` first.
- **`revision_count` renamed to `version`**, the opaque field zimit folds into the chunk
  cache key, and everything else dropped (9.30 MB → 1.87 MB, fetched at crawl start).

Validated through zimit's own code rather than by inspection: `parse_seed_file()` reads
25,525 seeds each with a version, `chunk_seeds()` yields **265 chunks** (min 25, mean 96.3,
max 334) with the front page in chunk 0, every seed preserved in order, and bumping one
page's version changes only its own chunk's cache key.

**The bucket is private** — an unauthenticated GET of that URL returns `403`. So the signed
seed-file fetch from openzim/zimit#632 is a prerequisite for Phase 4, not an optimisation.
Pass the seed file as a full URL and zimit signs it because the endpoint and bucket match
the configured credentials:

```
seed_file = https://s3.us-west-1.wasabisys.com/org-kiwix-dev-zimitchunks/seeds/scp-wiki-en.jsonl
s3_url_with_credentials = <Zimfarm secret>
chunk_size = 100
custom_css = assets/scp-custom.css
```

Regenerate with `python -m scpwiki.crom en --output data/seeds-en-phase4.jsonl`; the
transformation above is not yet scripted, which it should be before Phase 5.

## Blocking ads from a Zimfarm recipe

`block_rules` is **one regex string**, not JSON. browsertrix's `BlockRule` constructor
takes a string element as the URL regex with `type: "block"`:

```js
if (typeof data === "string") { this.url = new RegExp(data); this.type = "block"; }
```

zimit's `--blockRules` is a single-value string argument and the definition types it as a
string, so a task gets exactly one rule — the two rules the phases used therefore have to be
merged by alternation:

```
^https?://(([^/]+\.)?(scalibur\.io|confiant-integrations\.net|geoedge\.be|nitropay\.com|nitrocnct\.com|nit\.ro|btloader\.com|ad-delivery\.net|doubleclick\.net|inmobi\.com|adnxs\.com|amazon-adsystem\.com|casalemedia\.com|criteo\.com|pubmatic\.com|rubiconproject\.com|sharethrough\.com|openx\.net|3lift\.com|smartadserver\.com)(:\d+)?/|(?!scp-wiki\.wdfiles\.com)[^/]+\.wdfiles\.com/)
```

In the recipe JSON each backslash doubles, as JSON requires; in a UI field it is typed as
above. Verified against the crawler's own `new RegExp` over 15 URLs: the ad hosts and
foreign `*.wdfiles.com` stores block, while `scp-wiki.wdfiles.com`, the wiki itself,
`d3g0gp89917ko0.cloudfront.net`, `interwiki.scpwiki.com`, `cdn.scpwiki.com` and Google
Fonts all pass.

Set `block_ads = true` as well. Honest caveat: Phase 2 enabled both and measured ad payload
at 0.00%, so the contribution of each is not separated. What *is* measured is that zimit's
image already appends `hosts.anudeep.me`'s list to `/etc/hosts`, that it ran, and that ads
were still **21.2% of Phase 1's ZIM bytes** — so the `/etc/hosts` route alone is not enough,
and the explicit rules cover the hosts actually seen.

One thing to check on the worker: a value with no spaces is left unquoted in the recipe's
`str_command`, and this regex contains `|` and `()`. That is only a problem if anything
executes `str_command` through a shell rather than the `command` argv array.
