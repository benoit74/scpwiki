# [python-scraperlib] Two fuzzy rules for the SCP wiki

**Repo:** `openzim/python-scraperlib` · **Branch:** `scp-fuzzy-rules` ·
**Context:** [zim-requests#402](https://github.com/openzim/zim-requests/issues/402)

Both added to `rules/rules.yaml` with tests; `rules/generate_rules.py` regenerates the
Python and JS artifacts. 784 tests pass, 156 of them fuzzy-rule assertions.

## 1. `scp_alias_hosts` — canonicalise the wiki's alias hostnames

The English SCP wiki is served, identically and with **HTTP 200 rather than a
redirect**, on four hostnames: `scp-wiki.wikidot.com` (canonical), `scpwiki.com`,
`www.scpwiki.com` and `www.scp-wiki.net`. Pages link across them freely — SCP-4558's
own ListPages pager points at `http://www.scp-wiki.net/scp-4558/offset/1`.

Without canonicalisation the same article lands at several ZIM paths and cross-host
links resolve to nothing. Measured on a 10-page crawl: **30 broken links**, and
SCP-4558's entire offset chain stored twice under alias hosts with **nothing** under the
canonical one. `zimcheck` independently reported the favicon as redundant data across
two hosts.

```yaml
pattern: ^(?:www\.)?(?:scpwiki\.com|scp-wiki\.net)/(.*)
replace: scp-wiki.wikidot.com/\1
unreplace_pattern: (?!)
```

Two notes on the shape:

- **Anchored with `^`**, unlike most rules here, because it rewrites the *host*: an
  unanchored match would also rewrite a lookalike such as `evil-scpwiki.com`. Verified
  that `cdn.scpwiki.com` — a genuinely different host serving theme CSS — is untouched.
- **`unreplace_pattern` is the never-matching `(?!)`.** The forward rule cannot know
  which alias a canonical URL came from, and the overwhelming majority of
  `scp-wiki.wikidot.com` URLs were never aliased, so mapping them back to an alias would
  be wrong far more often than right. Leaving the canonical URL in place is both
  plausible and correct for the common case.

## 2. `scp_interwiki_frame` — collapse the interwiki sidebar's per-page query

Wikidot's interwiki sidebar loads in an iframe whose query carries the *containing*
page's name:

```
interwiki.scpwiki.com/interwikiFrame.html?lang=en&community=scp&pagename=scp-173
```

The frame is only a shell that fetches its data client-side, so the bytes are identical
for every `pagename`. In a 10-page crawl the WARC held **1 response + 9 revisits, all
`sha256:b0982d75…`**. Keeping the parameter therefore stores one identical copy per wiki
page — **21,584 entries, 13.7% of the 2026-03 SCP ZIM**.

```yaml
pattern: (interwiki\.scpwiki\.com/interwikiFrame\.html\?lang=[^&]+&community=[^&]+)&pagename=[^&]*
replace: \1
```

`lang` and `community` are deliberately preserved: they really do select different
content, and each language branch is built as its own ZIM.

`styleFrame.html` on the same host needs **no** rule — only a handful of distinct theme
URLs exist and they already dedupe.

## Verified by rebuilding an existing ZIM, with no re-crawl

| | before | after |
|---|---|---|
| link defects (`zimlint`) | 30 | **0** |
| `interwikiFrame` entries | 10 | **1** |
| entries / HTML entries | 436 / 63 | 420 / 53 |
| offset chains intact | 5, no gaps | 5, no gaps |
| `article_count` | 33 | 33 (unchanged) |

Checked that this deduplicates rather than deletes: SCP-4558's chain moved from 10
duplicate entries under two alias hosts to 5 under the canonical host.

## One caveat worth flagging

Rule 1 made a latent `warc2zim` bug much easier to hit: collapsing two URLs onto one
ZIM path can make a path its own revisit target, and `resolve_revisit_payload` has no
cycle guard. That is reachable from percent-encoding alone, so it is not caused by this
rule, but it is worth landing the warc2zim fix alongside. Filed separately.
