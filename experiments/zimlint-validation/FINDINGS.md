# zimlint validation

Run 2026-12-03 · crawler 1.15.4 + warc2zim via `local-zimit-proc:latest`

## The planned ground truth no longer exists

`docs/design.md` §7.1 called for validating `zimlint` against the 2026-03 SCP ZIM,
whose defects (SCP-2998, SCP-4558, SCP-9001, …) are documented on
openzim/zim-requests#402. **That artifact is gone**, checked 2026-12-03:

- `mirror.download.kiwix.org/zim/.hidden/dev/` returns 404 for the file *and* for the
  directory itself
- neither `library.kiwix.org` nor `dev.library.kiwix.org` has an SCP entry in its catalog

It was presumably removed after the "needs fixing" verdict.

## Substitute, which is strictly stronger

Rather than a real ZIM with a handful of *known-bad* pages, build a ZIM whose missing
pages are known **exhaustively**: crawl the R0 synthetic site with `--pageLimit 21`, so
the index links all 60 pages while only 20 are captured. That makes both recall *and*
precision measurable — against the real ZIM only recall on a few pages would have been.

| ZIM | Expectation | Result |
|---|---|---|
| Complete (61/61 pages) | no findings | 363 links checked, **0 escaped, 0 dangling** |
| Truncated (20/60 pages) | exactly the 40 uncaptured pages | **40 flagged, 0 false negatives, 0 false positives** |

Real-content validation is not lost, just moved: Phase 1 runs `zimlint` over a ZIM of 10
real SCP pages with known offset chains.

## The negative test caught two real bugs in zimlint

### Bug 1 — a port made every in-scope link look foreign

The first run of the truncated ZIM reported **0 escaped and 0 dangling** — a clean bill of
health for a ZIM missing two thirds of its pages. The 40 bad links had been filed as
"outbound to out-of-scope hosts (expected)".

Cause: the links carried `localhost:8099` while `--in-scope` was `localhost`, and the host
matcher compared the raw netloc, so the port made every in-scope link look foreign. Fixed
by comparing `urlsplit(...).hostname`, which drops the port and lowercases.

This would have been invisible on a positive-only test, and it would have mattered on the
real thing: a `scp-wiki.wikidot.com:443` link, or any explicit port, would have been
silently waved through by the one check meant to catch exactly that.

### Bug 2 — the dangling detector was dead code

Caught by a unit test immediately afterwards. `_resolve()` built a `zim://` base URL and
handed it to `urljoin`, but **`urljoin` only performs relative resolution for schemes it
knows**; for an unknown scheme it returns the link untouched. So every relative link
resolved to `None` and was skipped, and the dangling detector never ran at all.

The "0 dangling" figures in the table above were therefore *vacuous* when first measured.
They have since been re-measured with the fix (`urljoin` against a sentinel
`http://zim.invalid/` base) and are now genuine zeroes — correct, because warc2zim leaves
uncaptured in-scope links absolute rather than relative, as the next section describes.

Two bugs in a ~200-line tool, both in the detection paths rather than the plumbing, is the
argument for validating the reviewer before trusting it on 25,513 pages.

## Behavioural finding: warc2zim leaves uncaptured in-scope links *absolute*

All 40 missing pages surfaced as **escaped** (absolute `http://…` in the rewritten HTML),
not as dangling relative links. So `warc2zim` rewrites a link to a relative ZIM path only
when it has the target, and otherwise leaves the original URL in place.

That means the **escaped** detector is the primary one, and it is exactly the real-world
symptom reported on #402 ("the main meat still links out to the internet"). The dangling
detector stays as a secondary check for the case where an entry is referenced but absent.

## Reproducing

    experiments/zimlint-validation/run.sh
