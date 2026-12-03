# [warc2zim] Revisit records are silently dropped, losing pages — and can hang the conversion

**Repo:** `openzim/warc2zim` · **Branch with both fixes:** `revisit-cycle-guard`

Two defects in `Converter.resolve_revisit_payload` / `add_items_for_warc_record`. One
fix addresses both, but they are distinct and the second is worth guarding separately.

## 1. A revisit whose target's response comes later in the stream is dropped

`response_locations` is populated **only** during the main pass
(`converter.py:1090`), yet `resolve_revisit_payload` reads it during that same pass.
A revisit encountered before its target's response therefore cannot be resolved, and
the record is discarded with a `warning` — the page simply never reaches the ZIM.

This is not exotic. **Any crawl with `--workers > 1` is exposed**, because each worker
writes its own WARC file while the dedup index is shared: worker A registers a payload
digest, worker B writes a revisit against it, and A has not yet flushed its response.
Observed on an SCP crawl, 98 ms apart, in different files:

```
-0.warc.gz @16152677  revisit   /scp-6000/offset/3 -> /scp-6000/offset/4   18:19:55.433Z
-1.warc.gz @29669076  response  /scp-6000/offset/4                        18:19:55.531Z
```

`warc2zim` reads files in order, meets `-0` before `-1`, and drops offset/3. In the
resulting ZIM that page's chain is `[1, 2, 4]`.

Rebuilding a single-chunk, 2-worker crawl showed **9 unresolvable revisits** that had
simply never been looked for; they happened to be cache-buster URLs, so nothing looked
broken. A multi-chunk crawl lost a real article page.

### Suggested fix

`gather_information_from_warc()` already walks every record and already computes
`zim_path` for responses, so it can record response locations up front and prune to
the paths revisits ask for at the end of the pass. Result on the same WARCs:

| | before | after |
|---|---|---|
| unresolvable revisits | 9 | **0** |
| `scp-6000` chain | `[1, 2, 4]` | **`[1, 2, 3, 4]`** |
| entries / articles | 1,270 / 152 | 1,278 / 153 |

Caveat on the patch as written: it buffers a candidate location per processable
response before pruning, so peak memory scales with response count (~300k at full
branch scale). A variant that defers only the revisits which *failed* to a second pass
would be memory-optimal and is probably the better shape — happy to rework it that way.

## 2. `resolve_revisit_payload` can loop forever

```python
current = target_zim_path
while current not in self.response_locations:
    next_target = self.revisit_targets.get(current)
    if next_target is None:
        return None
    current = next_target
```

No visited set. `revisit_targets` is keyed by **ZimPath**, but the self-reference guard
compares **raw URLs**:

```python
if not refers_to_uri or refers_to_uri == url:
    return
```

So two URLs that differ only in ways normalisation erases record a path as its own
revisit target, and this spins at 100% CPU forever. **133 of 253 revisit pairs** in one
100-page crawl had distinct raw URLs normalising to a single ZimPath. Two causes, and
only one needs a fuzzy rule:

- a rule dropping a querystring collapses `…pagename=scp-5753` and `…pagename=scp-539`;
- **`local--code/theme:redtape/1` vs `theme%3Aredtape/1` collapses on percent-encoding
  alone** — no rule involved, so a vanilla crawl can reach this.

Fixing (1) makes this unreachable in practice, since the path then has a response
location and the loop exits immediately. A visited-set guard is still worth keeping:
a genuinely cyclic chain would otherwise be unbounded, and the failure mode is a
silent hang with no log output, which is expensive to diagnose.

Comparing normalised paths rather than raw URLs in `add_items_for_warc_record` would
also stop recording the self-reference in the first place.
