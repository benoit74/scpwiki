# [python-scraperlib] A fuzzy rule canonicalising the SCP wiki's alias hosts

Driver: [zim-requests#402](https://github.com/openzim/zim-requests/issues/402), plus #1829 (FR)
and #1830 (CN). Implemented in `rules/rules.yaml` with tests.

## Problem

`scp-wiki.wikidot.com` (canonical), `scpwiki.com`, `www.scpwiki.com` and `www.scp-wiki.net` all
serve the same content, with `200 OK` rather than a redirect, and pages link across them freely
— SCP-4558's own ListPages pager points at `http://www.scp-wiki.net/scp-4558/offset/1`.

On a 10-page crawl that cost: **30 escaped links** (3 per page) whose target *was* in the ZIM
under the canonical host, and **SCP-4558's entire offset chain stored only under alias hosts**
— 5 entries under `scpwiki.com`, 5 under `www.scp-wiki.net`, none canonical. `zimcheck`
independently flagged the duplicated favicon as redundant data.

This is a correctness problem, not a size one: links that should resolve inside the ZIM don't.

## Rule

```yaml
- name: scp_alias_hosts
  pattern: ^(?:www\.)?(?:scpwiki\.com|scp-wiki\.net)/(.*)
  replace: scp-wiki.wikidot.com/\1
  unreplace_pattern: (?!)
  unreplace: ""
```

Two deliberate choices:

- **Anchored with `^`**, unlike most rules in this file, because it rewrites the *host*: an
  unanchored match would also rewrite a lookalike such as `evil-scpwiki.com`. There is a test
  for that.
- **`unreplace_pattern` is the never-matching `(?!)`.** The forward rule cannot know which
  alias a canonical URL came from, and the overwhelming majority of `scp-wiki.wikidot.com` URLs
  were never aliased, so mapping them back would be wrong far more often than right. Leaving
  the canonical URL in place is both plausible and correct for the common case.

## Verification

Rebuilding the same ZIM with the rule: escaped cross-host links **30 → 0**, article count
unchanged, and no effect on any non-SCP host.

## Rejected: a rule for the interwiki frame

Recorded because it looks attractive and isn't. Wikidot's interwiki sidebar loads in an iframe
whose query carries the containing page's name, so the ZIM holds one entry per wiki page —
**21,584 entries, ~13.7%** of the 2026-03 SCP ZIM. A rule dropping `pagename` collapses them
to one.

Measured rather than assumed, it is not worth it:

- The frame is a **392-byte shell**, byte-identical for every `pagename` (checked live against
  four, including a long slug). So the saving is almost entirely dirent and path overhead —
  on the order of **0.007%** of a projected ~36 GiB ZIM. Entries are cheap.
- The rule would rest on a third party's payload staying page-independent. If that shell ever
  becomes page-specific, every page in the ZIM silently gets one page's sidebar. Tiny upside,
  unbounded downside.
- It buys nothing in function either way: the sidebar is populated at view time from
  `api.crom.avn.sh/graphql`, so it cannot work offline whatever `pagename` it sees.

Excluding `interwiki.scpwiki.com` from the crawl would remove the bytes as well, but it leaves
every one of those iframe references dangling, which is worse than keeping a resolvable empty
shell. Keeping them as they are is the right answer.
