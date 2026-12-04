# [python-scraperlib] Two fuzzy rules for the SCP wiki

Driver: [zim-requests#402](https://github.com/openzim/zim-requests/issues/402), plus #1829 (FR)
and #1830 (CN). Both rules are implemented in `rules/rules.yaml` with tests.

## 1. `scp_alias_hosts` — several hostnames, one wiki

`scp-wiki.wikidot.com` (canonical), `scpwiki.com`, `www.scpwiki.com` and `www.scp-wiki.net` all
serve the same content, with `200 OK` rather than a redirect, and pages link across them freely
— SCP-4558's own ListPages pager points at `http://www.scp-wiki.net/scp-4558/offset/1`.

On a 10-page crawl that cost: **30 escaped links** (3 per page) whose target *was* in the ZIM
under the canonical host, and **SCP-4558's entire offset chain stored only under alias hosts**
— 5 entries under `scpwiki.com`, 5 under `www.scp-wiki.net`, none canonical. `zimcheck`
independently flagged the duplicated favicon as redundant data.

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

## 2. `scp_interwiki_frame` — a per-page parameter on a page-independent payload

Wikidot's interwiki sidebar loads in an iframe whose query carries the *containing* page's
name. The frame is only a shell that fetches its data client-side, so the bytes are identical
whatever `pagename` says: a 10-page crawl produced **1 response and 9 revisit records, all the
same sha256**. Keeping the parameter stores one identical copy per wiki page — **21,584
entries, ~13.7%** of the 2026-03 SCP ZIM.

```yaml
- name: scp_interwiki_frame
  pattern: (interwiki\.scpwiki\.com/interwikiFrame\.html\?lang=[^&]+&community=[^&]+)&pagename=[^&]*
  replace: \1
  unreplace_pattern: (interwiki\.scpwiki\.com/interwikiFrame\.html\?lang=[^&]+&community=[^&]+)$
  unreplace: \1&pagename=main
```

`lang` and `community` are **preserved on purpose**: they really do select different content,
and each language branch is built as its own ZIM. Only `pagename` is dropped.

`styleFrame.html` on the same host is **left alone**, and tested as unchanged: it carries no
per-page parameter, and the handful of distinct theme URLs already dedupe on their own.

## Sequencing: this depends on openzim/warc2zim#516

Worth stating explicitly, because it is the one way merging this could hurt. `scp_interwiki_frame`
deliberately redacts per-page identity, so several distinct URLs come to share a single ZIM
path — and that is exactly the condition that exposed two bugs in warc2zim's revisit resolution
([openzim/warc2zim#516](https://github.com/openzim/warc2zim/pull/516)): a revisit whose target
collapses onto the revisit's own path made `resolve_revisit_payload` spin forever with no
output, and out-of-order revisits were being dropped silently.

Both are fixed there, and this rule is safe with that fix in place. Merged before it, it turns
a latent hang into a likely one for anyone converting the SCP wiki. More generally: any rule
that discards a query parameter can make a revisit chain non-acyclic, which is worth knowing
when reviewing future rules of this shape.

## Verification

Rebuilding the same ZIM with both rules: escaped cross-host links **30 → 0**, `interwikiFrame`
entries **10 → 1**, article count unchanged, and no effect on any non-SCP host.
