# [python-scraperlib] Two fuzzy rules for the SCP wiki

Driver: [zim-requests#402](https://github.com/openzim/zim-requests/issues/402) (plus #1829 FR,
#1830 CN). Both rules are in `rules/rules.yaml`; branch:
https://github.com/benoit74/scpwiki (`docs/upstream/`).

## 1. `scp_alias_hosts` — four hostnames, one wiki

`scp-wiki.wikidot.com`, `www.scpwiki.com`, `scpwiki.com` and `scp-wiki.net` all serve the same
content with `200 OK` (not redirects), and articles link across them freely. Without
canonicalisation the same article lands at up to four ZIM paths and cross-host links break.

```yaml
- name: scp_alias_hosts
  match: ^(?:www\.)?(?:scpwiki\.com|scp-wiki\.net)/
  replace: scp-wiki.wikidot.com/
  unreplace: true
```

Anchored at `^` so it only ever rewrites the host component, and `unreplace` keeps a plausible
original URL available to JS.

## 2. `scp_interwiki_frame` — per-page query, identical payload

Every article embeds an iframe whose URL carries that page's own identity:

```
interwiki.scpwiki.com/styleFrame.html?priority=0&theme=...&lang=en&wiki=scp-wiki&...
```

The response body is byte-identical for every page — in a 1,000-page crawl, 1 response plus 9
revisits all sharing one digest — but each distinct query string becomes its own ZIM entry.
In an existing SCP ZIM this accounts for **21,584 entries, 13.7% of the article namespace**.

```yaml
- name: scp_interwiki_frame
  match: ^interwiki\.scpwiki\.com/styleFrame\.html\?.*
  replace: interwiki.scpwiki.com/styleFrame.html
  unreplace: true
```

## Verification

Rebuilding an existing SCP ZIM with both rules: cross-host broken links **30 → 0**,
`interwikiFrame` entries **10 → 1**, article count unchanged, no change to any non-SCP host.
