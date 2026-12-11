# [zimit] Back-to-back crawler invocations hang forever waiting for redis

A chunked crawl of the SCP wiki ([zim-requests#402](https://github.com/openzim/zim-requests/issues/402))
hung for 17 hours, emitting `Waiting for redis at redis://localhost:6379/0` once a second and
never progressing. The task had to be killed.

## What happens

Each `crawl` invocation starts **its own** redis as a child process and kills it when it exits:

```js
const RUN_DETACHED = process.env.DETACHED_CHILD_PROC == "1";   // unset, so false
if (redisUrl.startsWith("redis://localhost:")) subprocesses.push(this.launchRedis());
process.on("exit", () => { for (const proc of subprocesses) proc.kill(); });
```

It only tries **once**. `initRedisWaitForSuccess()` then retries *connecting* forever, but
nothing ever retries the *spawn*. So if the port is still held when the spawn happens, the
crawl waits for a redis that will never arrive.

That is exactly what back-to-back invocations do. From the task log:

```
07:46:08 [info] Crawling done
07:46:08 INFO:Repair round 2/2: re-crawling 1 partially captured page(s)
07:46:08 INFO:Running: crawl --title ...
07:46:08 [warn] ioredis error
07:46:08 [warn] Waiting for redis at redis://localhost:6379/0     <- for the next 17 hours
```

Reproduced in the crawler image, 10 runs out of 10: start redis, signal it, immediately start
another — the second logs `Address already in use` and nothing is reachable on 6379. Measured
separately, the port becomes reusable after about **200 ms**, so a crawl launched in the same
second as its predecessor loses deterministically.

## Why it matters more than it used to

With a single crawl per run this was almost unreachable. Chunked crawling (#627) and the repair
rounds (#625) turn one invocation into hundreds — here 265 chunks plus up to two repair rounds
each — and a repair is launched in the same second as the crawl that preceded it, so it is the
one that reliably loses.

It also costs everything: a chunk is only cached once its repair completes, so a hang during
repair means nothing reaches the S3 cache. After 17 hours the bucket held **zero** chunks, and
a relaunch would start from scratch.

## A second, quieter symptom

Whether a chunk shares the previous chunk's dedup state is timing-dependent, with three
possible outcomes:

| old redis state when the next crawl spawns | result |
|---|---|
| gone | spawn succeeds, fresh state, chunk self-contained |
| still serving | spawn fails to bind, crawl connects to it, state shared |
| mid-shutdown | spawn fails, connect fails — **hang** |

Two identical sequential crawls of pages sharing an asset gave different WARC contents on
different runs for this reason. `clear_crawler_dedup_state()` from #627 tries to force the
first outcome, but it shells out to `redis-cli` at a moment when usually no redis is listening,
so it is unreliable.

## Suggested fix

Have zimit run **one** redis for the whole scraper run and pass `--redisStoreUrl` to every
invocation. The crawler's own spawn then fails harmlessly and every crawl connects to the same
server. That removes the race, makes dedup state deterministic instead of timing-dependent (so
`clear_crawler_dedup_state()` becomes meaningful), and replaces hundreds of redis start/stops
with one.

A smaller alternative is to wait for the port to be free before each invocation, which fixes
the hang but leaves the shared-state nondeterminism.

Either way the crawl should not be able to wait forever: a bounded wait would have turned 17
silent hours into a clear failure.
