# [python-scraperlib] A fuzzy rule canonicalising the SCP wiki's alias hosts

Driver: [zim-requests#402](https://github.com/openzim/zim-requests/issues/402), the English SCP
wiki. Implemented in `rules/rules.yaml` with tests.

This is English-only on purpose, checked rather than assumed:

- **French** (`fondationscp.wikidot.com`) has no alias. Across six pages — home, `liste-fr`,
  `scp-series`, `most-recently-created`, `system:recent-changes`, `canon-hub` — its own content
  is referenced only as `fondationscp.wikidot.com` (107 links) and `fondationscp.wdfiles.com`
  (30), with no `offset/` pager links at all. `fondationscp.net` resolves and answers `200`,
  but serves one 2,998-byte parking page for every path from Squarespace IPs, so it is not an
  alias and canonicalising it onto the wiki's paths would be actively wrong.
- **Chinese** (`scp-wiki-cn.wikidot.com`) has `scpwikicn.com`, which **302-redirects** to it,
  but nothing links to it: not the home page, not four articles. There is no alias URL in the
  content to canonicalise. (`sigma9.scpwikicn.com`, which CN pages reference heavily, is an
  asset CDN — a scope matter, not a rule.)

Worth being precise about why a redirect does not rescue this in general, since it is tempting
to think it does. Widening the crawl's scope so the alias gets visited and its `302` captured
only works if you are willing to crawl the alias host — and an enumerated crawl driven by a
seed list and a restrictive scope regex deliberately is not. Those URLs are never requested, so
no redirect record exists, and a link to one dangles exactly as it would for a `200`. Visiting
them merely to discover they redirect would also be wasted page loads.

That is the argument for fixing this with a fuzzy rule rather than with scope: the rule
rewrites the link's path at conversion time, costing no requests at all. The English aliases
need it because pages genuinely link to them; FR and CN do not, because nothing does.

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

- **Anchored with `^`**, unlike most rules in this file, because it rewrites the *host* — and
  that is not hypothetical. Sibling language branches live on subdomains of these very
  domains: `ko.scp-wiki.net` appears in other branches' interwiki links, and an unanchored
  match would rewrite the Korean wiki onto the English one. Tested, along with a lookalike
  (`evil-scpwiki.com`).
- **`unreplace_pattern` is the never-matching `(?!)`.** The forward rule cannot know which
  alias a canonical URL came from, and the overwhelming majority of `scp-wiki.wikidot.com` URLs
  were never aliased, so mapping them back would be wrong far more often than right. Leaving
  the canonical URL in place is both plausible and correct for the common case.

## Verification

Rebuilding the same ZIM with the rule: escaped cross-host links **30 → 0**, article count
unchanged, and no effect on any non-SCP host.

One caveat on the host list, found while re-checking: as of 2026-12-04 only `scpwiki.com` and
the canonical host still answer `200` — `www.scpwiki.com` and `www.scp-wiki.net` now `301` to
`scpwiki.com`. The crawl evidence above is from 2026-12-03, so part of the alternation is
currently redundant. It is harmless (a rewritten redirect source collapses onto the canonical
path, and warc2zim skips the resulting self-redirect) and it guards against the aliases
flipping back, which is how they behaved when crawled — but a maintainer may reasonably prefer
to narrow it to `scpwiki.com`.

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
