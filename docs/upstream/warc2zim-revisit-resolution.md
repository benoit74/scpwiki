# [warc2zim] Revisit records are dropped when their target's response is read later, losing pages

Found while working on the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)).
Two related problems in revisit resolution; both have a fix and a regression test ready.

## 1. Silent page loss

`response_locations` is populated during the main record pass (`converter.py:1106`), but
`resolve_revisit_payload` reads it during that same pass. A revisit encountered **before** its
target's response therefore cannot be resolved, the record is dropped with a `warning`, the
page never reaches the ZIM — and the conversion exits 0.

**Any crawl with `--workers > 1` is exposed.** Each worker writes its own WARC file while the
dedup index is shared, so worker B can write a revisit against a digest worker A has registered
but not yet flushed:

```
crawl-0.warc.gz  revisit   /scp-6000/offset/3 -> /scp-6000/offset/4   18:19:55.433Z
crawl-1.warc.gz  response  /scp-6000/offset/4                         18:19:55.531Z
```

98 ms apart, in different files. warc2zim reads files in order, meets `crawl-0` first, and drops
offset/3 — the article's pagination chain came out as `[1, 2, 4]`.

### Fix

Defer the revisits that fail to resolve, and retry them once the record loop is over. By then
`response_locations` and `revisit_targets` are both complete, and the creator is still open.

This needs no extra pass over the WARCs and no new per-response state: the deferred list holds
**two `ZimPath`s per out-of-order revisit** (9 of them in the crawl above). `response_locations`
itself is already bounded to `revisit_target_paths`, which the gather pass knows in full before
the main pass starts, so every revisit target's location is guaranteed to be recorded by the end
of the loop.

The alternative — recording response locations up front in `gather_information_from_warc()` —
also works and is a smaller diff, but it buffers a location for every processable response,
which is the one thing worth avoiding here (measured ~300 B/entry, so ~0.6 GB on a 2.2M-record
corpus).

## 2. `resolve_revisit_payload` can loop forever

```python
while current not in self.response_locations:
    next_target = self.revisit_targets.get(current)
    if next_target is None:
        return None
    current = next_target
```

No visited set, and the self-reference guard in `add_items_for_warc_record` compares **raw
URLs** (`refers_to_uri == url`) while `revisit_targets` is keyed by `ZimPath`. So whenever a
revisit and its target normalise to one path, that path is recorded as its own revisit target
and this spins at 100% CPU with no output — a build that never finishes and never says why.
We hit it reproducibly at the same record, twice.

**The underlying issue is fuzzy rules that redact information.** A rule which drops a query
parameter makes genuinely different resources share one ZIM path, so a revisit chain is not
guaranteed to be acyclic. Ours is a case in point: the SCP wiki embeds a per-page iframe whose
URL carries `pagename`, a rule drops it, and a revisit for page A's frame referring to page B's
frame then collapses onto a single path. With that rule active, 133 of 253 revisit pairs in a
100-page crawl had distinct raw URLs normalising to one path.

Percent-encoding alone can do it too — `theme:redtape/1` and `theme%3Aredtape/1` normalise
identically — though every instance we actually observed came from the fuzzy rule.

### Fix

Compare **normalised paths** rather than raw URLs when recording the target, so the
self-reference is never recorded in the first place; and keep a visited-set guard in the loop,
since a redacting rule can also produce a longer cycle. Worth having both: the failure mode is
a silent hang.

## Aside: which converter state actually grows with the corpus

Raised because we were sizing a 25k-page branch, and our first estimate was wrong — peak RSS
was 587 MiB over 89k records, and extrapolating that linearly is invalid, since most of it is
per-record HTML rewriting that does not grow with corpus size.

What does grow is `expected_zim_items` and `added_zim_items`, one `ZimPath` per processable
record each, measured at ~120 B/entry excluding the retained string (~230 B/entry with it) —
so together roughly 1 GB at 2.2M records. Both are used purely for membership testing (aside
from `missing_zim_paths` reporting, which needs the values), so keying them by a fixed-width
digest instead would cut that by about 3× if it ever becomes the constraint. Not needed for
this fix — just noting where the ceiling is, and asking whether both sets are really necessary
or whether one could be derived.
