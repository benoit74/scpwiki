# [warc2zim] Revisit records are dropped when their target's response comes later, losing pages

Found while working on the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)).

## 1. Silent page loss

`response_locations` is populated only in the main pass (`converter.py:1090`), but
`resolve_revisit_payload` reads it during that same pass. A revisit encountered **before** its
target's response therefore cannot be resolved, and the record is discarded with a `warning` —
the page never reaches the ZIM, and the conversion exits 0.

**Any crawl with `--workers > 1` is exposed.** Each worker writes its own WARC file while the
dedup index is shared, so worker B can write a revisit against a digest worker A has registered
but not yet flushed:

```
-0.warc.gz  revisit   /scp-6000/offset/3 -> /scp-6000/offset/4   18:19:55.433Z
-1.warc.gz  response  /scp-6000/offset/4                         18:19:55.531Z
```

warc2zim reads files in order, meets `-0` first, and drops offset/3. A single-chunk 2-worker
crawl showed 9 unresolvable revisits; a multi-chunk crawl of the same site lost an article page.

### Suggested fix

`gather_information_from_warc()` already walks every record and computes `zim_path` for
responses, so it can record response locations up front and prune to `revisit_target_paths` at
the end of that pass. On the same WARCs: unresolvable revisits 9 → 0, and the affected chain
went from `[1, 2, 4]` to `[1, 2, 3, 4]`.

Caveat: that buffers a location per processable response, so peak memory scales with response
count (~587 MiB at 89k records; ~10–15 GiB extrapolated to 2.2M). Deferring only the revisits
that *failed* to a second pass would be memory-optimal and is probably the better shape — happy
to implement it that way.

## 2. `resolve_revisit_payload` can loop forever

```python
while current not in self.response_locations:
    next_target = self.revisit_targets.get(current)
    if next_target is None:
        return None
    current = next_target
```

No visited set. `revisit_targets` is keyed by `ZimPath`, but the self-reference guard in
`add_items_for_warc_record` compares **raw URLs** — so two URLs that normalisation collapses
record a path as its own revisit target and this spins at 100% CPU with no output.

Reachable without any fuzzy rule: `local--code/theme:redtape/1` and `theme%3Aredtape/1`
collapse on percent-encoding alone. In one 100-page crawl, 133 of 253 revisit pairs had
distinct raw URLs normalising to a single path.

Fixing (1) makes this unreachable in practice, but a visited-set guard is worth keeping since
the failure mode is a silent hang. Comparing normalised paths rather than raw URLs would also
stop the self-reference being recorded at all.

Branch with both fixes: https://github.com/benoit74/scpwiki (see `docs/upstream/`).
