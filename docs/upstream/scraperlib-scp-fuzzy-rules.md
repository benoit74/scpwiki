# [python-scraperlib] A fuzzy rule canonicalising the SCP wiki's alias hosts

Driver: [zim-requests#402](https://github.com/openzim/zim-requests/issues/402), the English SCP
wiki. Implemented in `rules/rules.yaml` with tests.

This is English-only on purpose, checked rather than assumed:

- **French** (`fondationscp.wikidot.com`) has no alias. Its home page and four articles link
  only to the canonical host for their own content. `fondationscp.net` does resolve and answer
  `200`, but it serves a parking page (`Prochainement disponible`), so canonicalising it onto
  the wiki's paths would be actively wrong.
- **Chinese** (`scp-wiki-cn.wikidot.com`) has `scpwikicn.com`, which **302-redirects** to it,
  and no page we checked links to it at all. Even if one did, a redirect is enough: include the
  alias in the crawl's scope and warc2zim turns the captured `302` into a ZIM redirect, so the
  link resolves to the real entry. (`sigma9.scpwikicn.com`, which CN pages reference heavily,
  is an asset CDN — also a scope matter, not a rule.)

The English aliases need a rule precisely because they answer `200` instead of redirecting:
the content is duplicated rather than pointed at, so there is no redirect for warc2zim to
turn into anything.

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
