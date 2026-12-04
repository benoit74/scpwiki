# Open questions

Things needing a decision, with my recommendation where I have one. Nothing here blocks
Phase 3 or the upstream drafts.

## 0. New from Phase 3

- ~~Percent-encoded colons are the biggest link defect~~ — **withdrawn: that was a bug in
  `zimlint`**, which compared raw paths without percent-decoding. kiwix-serve decodes before
  lookup, so both spellings resolve. Fixed; 16,375 of the 28,767 reported dangling links were
  invented. Real remainder is 12,392, of which ~1,792 are deliberate (blocked ads and foreign
  file stores) and ~7,686 cosmetic (trailing slashes, Apple touch icons).
- ~~Narrow the `/code` exclusion~~ — measured at **12** dangling links, not a priority.
- **`zimlint` had three resolver bugs**, which together invented 74% of the reported dangling
  links (28,767 → 7,475): no percent-decoding, and `normpath` stripping a meaningful trailing
  slash. Both fixed and verified against kiwix-serve. Worth remembering that this tool's
  output needs checking against the server before any of it is believed.
- **A trailing-slash redirect option** would fix none of today's findings, but the gap is
  real and unexercised: `scp-2998/` is a 404 and kiwix-serve does not normalise. If added it
  must work both ways, since one ZIM holds the home page at `<host>/` and articles at
  `<host>/<page>`.
- ~~`styleFrame` theme variants~~ — **investigated and withdrawn.** Not the foreign-filestore
  block: it was a fifth `zimlint` resolver bug (`urljoin` collapsing `//` inside an embedded
  theme URL). The targets were present all along.
- **`zimlint` had five resolver bugs**, which invented 83% of the reported dangling links
  (28,767 → 4,853). It now has `--verify-with` to confirm findings against a live
  `kiwix-serve`, and should always be run that way. Its own validation harness only covered a
  synthetic site with simple relative links, which is why none of this surfaced earlier.
- **661 dangling links remain uncharacterised** (14% of 4,853; 0.3% of all links checked).
  The rest are 2,639 Apple touch icons nothing fetches and 1,553 deliberate blocks.
- **Sandbox *page* hosts still leak** (`scp-sandbox-3.wikidot.com`, 1 entry, 5 MB). The
  negative-lookahead rule covers `*.wdfiles.com` only.
- **`warc2zim` peak memory extrapolates to ~10–15 GiB** for the full branch. Worth landing
  the memory-optimal revisit fix (defer only failed revisits) before Phase 4 — happy to
  rework the patch that way.
- **Phase 4 concurrency: `--parallel 1`** (decided). At 3 there were zero crawler failures
  but ~4× the partial captures; the repair passes cost more than the parallelism saves.

## 0b. Settled: how the seed list reaches a Zimfarm task

- `seed_file`, `scope_include_rx` and `use_sitemap` are **already exposed** —
  `offliner-definition.json` uses snake_case and an earlier note here wrongly claimed they
  were missing. Nothing needs adding.
- A Zimfarm task **may be relaunched freely**, so the only constraint is that no flag value
  changes between runs. A fixed `seed_file` URL satisfies that.
- `seed_file` should accept a **full S3 URL including host and bucket**: a plain GET on a
  public bucket, signed with `--s3-url-with-credentials` when that URL's endpoint *and*
  bucket match. Signing only on a match is what stops credentials reaching a host they were
  not configured for.
- `seed_file` should also accept an **optional JSONL** form carrying an opaque `version` per
  URL, which zimit never interprets and only folds into the chunk cache key.
- The upstream work is **two issues**: partial-capture repair (unconditional, no flags, no
  seed list — file first) and chunked crawling.
- **Chunking defaults on whenever `seed_file` is passed, at 100 seeds per chunk.** Measured
  overhead ~2.5% (1.2% browser starts, 1.3% WARC volume, 0% ZIM), against losing a whole
  crawl to one late failure. `--chunk-size 0` disables it.
- **Sequencing:** the `warc2zim` revisit fix must land before chunking defaults on, since
  chunking reorders records and that is what exposes the silent page loss.
- **Open:** with chunking, the chunk holding `seeds[0]` is load-bearing — `warc2zim` aborts
  if the main page was not captured, so one bad chunk out of 256 can still mean no ZIM.

## 1. Licence for this repo

This repo has **no LICENSE**. I deliberately did not pick one: the wrong licence is hard to
undo. openZIM convention is GPL-3.0-or-later. Say which and I will add it. Less pressing
while the repo is not public, but it gates ever making it so.

## 2. Does Phase 4 run as one Zimfarm task or several?

See `docs/zimfarm.md`. A full-branch crawl is measured in days. The chunk cache makes a
cancelled task cheap to resume, but only if a recipe may be re-run until it converges. If a
task must finish in one go, the branch may have to be split across recipes — which conflicts
with one ZIM per branch.

## 3. Blocking other branches' file stores — confirm the trade-off

Each Wikidot wiki has its own `<name>.wdfiles.com`, which is how draft wikis and other
branches leaked in (1.77 GiB of `scp-sandbox-3` and 700 MiB of `fondationscp` in the 2026-03
ZIM). A negative lookahead now blocks every `*.wdfiles.com` except this branch's own.

**Cost:** a page that legitimately embeds an image from another branch loses it. Phase 3's
dangling-link report will show how often that happens; if it is common, the rule may need to
allow cross-branch *files* while still excluding sandbox wikis.

## 4. `zimcheck` still fails on dangling internal links

Not yet addressed, and the remaining Phase 2 criterion. Four classes:

- Apple touch icons (`local--iosicon/*`) referenced in `<head>` and never fetched by any
  browser — could be stripped or captured.
- Nav-sidebar social icons on `*.wdfiles.com`, referenced but not fetched.
- `component:pages/code/N` — **self-inflicted**: our own `/code` path exclusion removes the
  pages these link to. Probably the exclusion should be narrowed.
- Author avatars, now largely fixed by the repair pass (99 of 101 captured, up from 37).

Is a dangling `<link rel="apple-touch-icon">` worth failing a quality gate over, or should
the custom CSS strip them?

## 5. The forum, for later

Out of scope per the earlier decision, to be its own ZIM and its own request. Worth noting
that pagination there is driven by JS click events, so it needs `--clickSelector` or a custom
behavior — a different mechanism from the offset chains, not a reuse of this work.

## 6. Should enumeration move to the sitemap rather than Crom?

**The SCP wiki publishes a sitemap** — advertised in `robots.txt`, a 17-file index of
~10,000 URLs each, with `<lastmod>` on nearly every entry. I went to a third-party index
without checking, which was the wrong order: `zimit` already has `--useSitemap`, and
`<lastmod>` is exactly the staleness key the chunk cache needs.

It is not a straight swap, though. The sitemap carries ~170,000 URLs against Crom's 25,513
content pages, so it evidently includes forum threads, system pages and variants — all of
which would need filtering. And it has no category, tags or rating, which is what the
stratified sampling relies on.

So: sitemap as the portable default with a per-site filter, Crom kept for the metadata? Or
sitemap for the URL set and Crom only for `revisionCount`? The latter removes the hard
dependency on a third party for *what exists* while keeping the cheap staleness signal.

## 7. Should the enumerator fall back off Crom?

Everything currently depends on Crom's GraphQL index for the page list. It is a third party,
and if it goes away the design needs Wikidot's own `/system:list-all-pages`. A fallback was
planned but never built, since Crom has been reliable and exposes `revisionCount`, which is
what makes the incremental cache work. Worth building before Phase 4 commits days of crawling
to it?

## Menu links the custom CSS deliberately leaves alone

`assets/scp-custom.css` hides the menu links that **cannot** work offline — the
`random:` modules, `system:` pages, forum links, tag search. These it leaves,
because whether they work depends on the seed list rather than on the live site:

| link | target | why it was left |
|---|---|---|
| New Pages | `/new-pages-feed` | a ListPages page ; captured if Crom enumerates it, and then a frozen but readable snapshot |
| Shortest / Top Rated | `/shortest-pages-this-month`, `/top-rated-pages-this-month` | same, and the "this month" framing is misleading offline either way |
| Lowest Rated Pages | `/lowest-rated-pages` | same |
| Staff List etc. | `05command.wikidot.com` | hidden, since that wiki is out of scope — but the same applies to any other sibling wiki a menu links to |

Decide once the Phase 4 seed list exists: anything in it stays, anything not in
it should join the hidden set. A dangling-link report over the built ZIM answers
this directly.
