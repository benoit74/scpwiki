# [zimit] Optional S3 cache for crawled chunks, so a dead scraper resumes from the bucket

> Filed as https://github.com/openzim/zimit/issues/628, draft PR https://github.com/openzim/zimit/pull/632
Builds on chunked crawling ([#627](https://github.com/openzim/zimit/issues/627)). Driver: the SCP wiki
([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)), where several
previous attempts died mid-crawl and lost everything.

## Proposal

Upload each chunk's WARCs as the chunk completes, and reuse them on a later run. A scraper that
dies — or a Zimfarm task that is relaunched — then resumes from the bucket instead of from
zero, with no flag changes between runs.

zimit has no S3 support today (no flag, no `kiwixstorage` dependency), so this is new. It
should follow the `--s3-url-with-credentials` convention other openZIM scrapers already use.

## Reuse key

The key must fold:

- **chunk membership** — which seed URLs are in it;
- **an opaque per-seed `version`** (see below), so a changed page invalidates only its chunk;
- **the crawler version**, since its output is what is being cached;
- **whether the chunk completed.** This one is easy to miss and expensive to get wrong: caching
  an incomplete chunk makes the loss permanent, because every later run then satisfies itself
  from the bucket. Partial captures are common (see
  [#625](https://github.com/openzim/zimit/issues/625)), and nothing else in the key changes
  when a capture was merely partial.

Deliberately **not** the warc2zim version: WARCs are inputs to warc2zim, so upgrading it should
reuse them rather than re-crawl.

## Expiry

One month is a reasonable floor. This belongs at the bucket, not in the scraper — nothing in a
scraper run can clean up keys that no later run will ever look for again.

A plain S3 **lifecycle expiration rule** scoped to the cache's key prefix is the right
mechanism. Worth flagging what to avoid: `kiwixstorage`'s `set_bucket_autodelete_after()` and
`set_object_autodelete_on()` implement expiry through Wasabi *compliance* settings, which also
make objects **immutable until retention expires**. A chunk cache needs to overwrite a key when
a chunk is re-crawled, so compliance-based retention breaks it — we hit exactly that on a
bucket configured with object lock, where the overwrite was refused and the partial copy
survived.

One consequence to accept: lifecycle expiry counts from object age, not last use, so a chunk
still being reused expires a month after it was written. The cost is re-crawling that chunk.
Re-uploading on a cache hit would refresh it, but at the price of the bandwidth the cache was
meant to save, so it is not worth doing by default.

## `seed_file` from a private bucket

`seed_file` is already exposed in `offliner-definition.json` and already downloads an
`https://` URL (`zimit.py:862`), so a seed file on a **public** bucket works today. Two
additions:

- **Sign the request when the seed file's endpoint *and* bucket match the configured
  `--s3-url-with-credentials`**, so a private bucket works too. Only on a match — zimit must
  never send credentials to an unconfigured host. Both path-style and virtual-hosted-style
  forms.
- **An optional JSONL form**, `{"url": …, "version": …}` per line. `version` is **opaque**:
  zimit never interprets it, only folds it into the reuse key. For a wiki it is a revision
  count; for anything else, whatever the producer wants. Without it the cache can still key on
  membership and crawler version, but it cannot tell that a page changed.
