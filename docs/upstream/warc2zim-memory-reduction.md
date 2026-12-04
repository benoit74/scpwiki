# [warc2zim] Reduce memory consumption on very large websites, if it ever becomes a constraint

> Filed as https://github.com/openzim/warc2zim/issues/517

Not a problem today — filing it so the ceiling is written down somewhere rather than
rediscovered. Noticed while sizing a conversion of the SCP wiki
([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)), ~25,500 pages.

## Where the memory goes

Measured peak RSS was **587 MiB over 89,000 records**. Most of that is per-record HTML
rewriting, which does not grow with the size of the corpus — so that figure cannot be
extrapolated linearly, and an early estimate of ours that did so was badly wrong.

What *does* grow with the corpus is the converter's two path sets, one `ZimPath` per
processable record each:

- `expected_zim_items`
- `added_zim_items`

Measured at roughly **120 B/entry** excluding the retained path string, or **~230 B/entry**
including it — so together on the order of **1 GB at ~2.2M records**. Fine on a dedicated
machine, less comfortable on a shared worker.

## Two things that could be done

1. **Key them by a fixed-width digest.** Both sets are used purely for membership testing —
   the one consumer that needs actual values is `missing_zim_paths`, which is only populated
   under `--verbose`. Replacing the stored `ZimPath` with, say, a 64-bit digest of the path
   would cut the per-entry cost by roughly 3×, at the price of a theoretical collision.

2. **Check whether both sets are needed.** `expected_zim_items` is built by the gather pass
   and `added_zim_items` during the main pass, and the latter is close to a subset of the
   former. Someone who knows the intent may see a way to derive one from the other, or from
   state the creator already holds, rather than keeping two full sets.

Only worth doing if a real conversion ever runs into it — raising it now because the
information was measured anyway and would otherwise be lost.
