# [zimit] A large seed list is expanded into argv and will fail with E2BIG

Found while preparing a ~25,500-page crawl of the SCP wiki
([zim-requests#402](https://github.com/openzim/zim-requests/issues/402)).

## Problem

zimit reads its seed list — from `--seeds` or `seed_file` — and passes it to the crawler as one
argument per seed (`zimit.py:948`):

```python
for seed in seeds:
    crawler_args.append("--seeds")
    crawler_args.append(seed)
```

`subprocess.run` hands that to `execve`, so it is bounded by `ARG_MAX`, which on a typical
Linux host is **2 MiB shared between `argv` and the environment**. At 25,513 seeds averaging
~62 characters, the seed arguments alone come to **~1.79 MB — about 85% of the limit**.

A seed list moderately larger than this one wiki's therefore fails with `E2BIG`, and nothing in
zimit's output would explain why. It also scales with URL length, so a site with long slugs
hits it sooner.

## Fix

The crawler already accepts a seed file: `--seedFile` (alias `--urlFile`), "read a list of seed
urls, one per line, from the specified file" (`util/argParser.js`). zimit can write the seeds it
has resolved to a file in its temp dir and pass that path, instead of expanding them into
`argv`.

zimit already materialises a seed file in the `https://` case (`zimit.py:862`), so the plumbing
is mostly there — what changes is that the crawler receives a path rather than a list.

One detail to preserve: `seeds[0]` is used as warc2zim's `--url` (`zimit.py:881`), so the
resolved list is still needed in-process, and the order of the file must stay stable.

Filed separately from the chunked-crawling proposal because it stands on its own: the limit is
reachable today, by any crawl with a large seed list, whether or not chunking ever lands.
