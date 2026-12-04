"""Durable chunk storage on S3.

A completed chunk is uploaded as it finishes, so a scraper that dies outright —
crashed container, lost machine, fresh worker — resumes from the bucket instead of
re-crawling days of work (docs/design.md §2.5). The same objects double as a
cross-run cache: a chunk whose pages have not been edited upstream is never
re-crawled at all, which is the concrete answer to zimit #333.

Follows the convention already used by ifixit, sotoki, youtube and the zimfarm:
`kiwixstorage` with a single `--s3-url-with-credentials` value. Credentials are
supplied at run time and never stored in this repo.

One object per chunk, `chunks/<site>/<chunk_id>.tar.gz`, carrying a `cache_key`
metadata tag. Reuse is a single HEAD against that tag, so deciding whether 250
chunks are still good costs 250 HEADs and no payload transfer.
"""

import hashlib
import io
import os
import re
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from scpwiki.chunk import Chunk

# A dedicated top level, because org-kiwix-zimit is shared with other zimit data
# (browser profiles, optimisation caches), and a retention rule for these chunks
# should be expressible as a single prefix.
KEY_PREFIX = "chunk-cache"

# The S3 URL carries the secret access key in its query string, so it is never
# accepted as a command-line value and never logged. It is read from a file (or
# this env var) by the code that needs it, so the value does not pass through a
# shell command, the process list, shell history, or a transcript of the session.
S3_URL_ENV = "SCPWIKI_S3_URL"
_SECRET_PARAMS = ("secretAccessKey", "keyId")


def redact(text: str) -> str:
    """Blank out credential values so a URL is safe to log or raise."""
    for param in _SECRET_PARAMS:
        text = re.sub(
            rf"({param}=)[^&\s]*", r"\1<redacted>", text, flags=re.IGNORECASE
        )
    return text


def read_s3_url(url_file: Path | None = None) -> str:
    """Resolve the S3 URL from a file or the environment.

    A file is preferred: an env var is readable via /proc for the same user and
    leaks into `docker inspect` when forwarded with `-e`.
    """
    if url_file:
        url = url_file.read_text().strip()
        if not url:
            raise ValueError(f"{url_file} is empty")
        return url
    url = os.environ.get(S3_URL_ENV, "").strip()
    if not url:
        raise ValueError(
            f"no S3 URL: pass --s3-url-file, or set {S3_URL_ENV}"
        )
    return url


def cache_key(chunk: Chunk, crawler_version: str, *, complete: bool = True) -> str:
    """The single value that decides whether a stored chunk may be reused.

    Covers the chunk's membership, its pages' revisions (both already folded into
    `content_key`), the crawler version, and whether the capture was complete. It
    deliberately does **not** cover the warc2zim version: chunks hold raw
    captures, so a conversion-side fix is applied by re-running the build over the
    same chunks rather than re-crawling them.

    Completeness has to be part of this. Membership and revisions are unchanged
    when a page merely outran its load budget, so without it a partially captured
    chunk would satisfy the cache and be reused by every later run -- making the
    loss permanent on a site whose defining trait is being intermittently slow.
    """
    digest = hashlib.sha256()
    digest.update(chunk.content_key.encode())
    digest.update(b"|crawler=")
    digest.update(crawler_version.encode())
    digest.update(b"|complete=1" if complete else b"|complete=0")
    return digest.hexdigest()[:16]


def _safe_namespace(zim_name: str) -> str:
    """Reject anything that would escape or blur the key namespace."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", zim_name):
        raise ValueError(
            f"unsafe S3 key namespace {zim_name!r}: expected a ZIM name such as "
            "'scp-wiki_en_all'"
        )
    return zim_name


def object_key(zim_name: str, chunk: Chunk) -> str:
    """Stable S3 key for a chunk, namespaced by ZIM name.

    The bucket is shared across all runs, so the ZIM name is what keeps one
    recipe's chunks from colliding with another's.

    Keyed on `chunk_id` (membership only), so a re-crawled chunk overwrites its
    predecessor rather than accumulating a copy per capture state. That needs a
    *mutable* bucket: an object-locked one refuses the overwrite, and the stale
    copy then wins forever.
    """
    return f"{KEY_PREFIX}/{_safe_namespace(zim_name)}/{chunk.chunk_id}.tar.gz"


def manifest_key(zim_name: str) -> str:
    """Where the run manifest lives, so a fresh host can rebuild run state."""
    return f"{KEY_PREFIX}/{_safe_namespace(zim_name)}/manifest.json"


@dataclass
class ChunkStore:
    """Upload and retrieve completed chunks.

    `url` is the kiwixstorage form, e.g.
    `https://s3.us-west-1.wasabisys.com/?keyId=…&secretAccessKey=…&bucketName=…`
    """

    url: str
    zim_name: str
    crawler_version: str

    def __post_init__(self):
        from kiwixstorage import KiwixStorage  # imported late: optional dependency

        self._storage = KiwixStorage(self.url)

    @classmethod
    def from_file(
        cls, url_file: Path | None, zim_name: str, crawler_version: str
    ) -> "ChunkStore":
        """Build a store from a credentials file or the environment."""
        return cls(read_s3_url(url_file), zim_name, crawler_version)

    def __repr__(self) -> str:
        # The default dataclass repr would print the URL, and therefore the
        # secret, into any traceback that happens to include this object.
        return (
            f"ChunkStore(zim_name={self.zim_name!r}, bucket=<from credentials>)"
        )

    def check(self) -> None:
        """Fail fast on bad credentials, before a long crawl rather than after."""
        try:
            self._storage.check_credentials(
                list_buckets=True, bucket=True, write=True, read=True, failsafe=False
            )
            # Write the same key twice. Chunks are overwritten in place on
            # re-crawl, and object lock only refuses the *second* write -- so a
            # locked bucket passes every single-write check and then fails per
            # chunk, hours in. That is how the first bucket got through.
            probe = f"{KEY_PREFIX}/{_safe_namespace(self.zim_name)}/.writable-probe"
            for _ in range(2):
                self._storage.put_text_object(key=probe, content="probe")
        except Exception as exc:
            # Credential errors routinely echo the URL back; re-raise redacted so
            # the secret cannot reach a log or a session transcript.
            raise RuntimeError(f"S3 check failed: {redact(str(exc))}") from None

    def is_reusable(self, chunk: Chunk) -> bool:
        """True when the bucket holds a **complete**, still-valid copy.

        A partially captured chunk deliberately fails this: it should be fetched
        (so its good pages are kept) and its missing pages repaired, not reused as
        if it were whole. See `fetch_for_repair`.
        """
        return bool(
            self._storage.has_object_matching_meta(
                object_key(self.zim_name, chunk),
                tag="cache_key",
                value=cache_key(chunk, self.crawler_version, complete=True),
            )
        )

    def fetch_for_repair(self, chunk: Chunk) -> bool:
        """True when the bucket holds an incomplete copy worth repairing."""
        return bool(
            self._storage.has_object_matching_meta(
                object_key(self.zim_name, chunk),
                tag="cache_key",
                value=cache_key(chunk, self.crawler_version, complete=False),
            )
        )

    def upload(
        self,
        chunk: Chunk,
        warc_dir: Path,
        manifest: bytes,
        *,
        incomplete_pages: list[str] | None = None,
    ) -> str:
        """Archive a completed chunk's WARCs plus its manifest, and store them.

        Streams through a temporary file rather than memory: a chunk's WARCs can
        run to hundreds of megabytes.
        """
        warcs = sorted(warc_dir.glob("*.warc.gz")) + sorted(warc_dir.glob("*.warc"))
        if not warcs:
            raise ValueError(f"no WARCs to upload in {warc_dir}")

        complete = not incomplete_pages
        key = object_key(self.zim_name, chunk)
        with tempfile.NamedTemporaryFile(suffix=".tar.gz") as bundle:
            with tarfile.open(fileobj=bundle, mode="w:gz") as archive:
                for warc in warcs:
                    archive.add(warc, arcname=f"archive/{warc.name}")
                info = tarfile.TarInfo("chunk.json")
                info.size = len(manifest)
                archive.addfile(info, io.BytesIO(manifest))
            bundle.flush()
            bundle.seek(0)
            self._storage.upload_fileobj(
                fileobj=bundle,
                key=key,
                meta={
                    "cache_key": cache_key(
                        chunk, self.crawler_version, complete=complete
                    ),
                    "content_key": chunk.content_key,
                    "chunk_id": chunk.chunk_id,
                    "crawler_version": self.crawler_version,
                    "pages": str(chunk.size),
                    "complete": "1" if complete else "0",
                    # Which pages still need repairing, so a run resuming from the
                    # bucket alone knows what to re-crawl without re-crawling the
                    # chunk. Capped: S3 metadata is limited to ~2 KB per object.
                    "incomplete_pages": ",".join(
                        sorted(incomplete_pages or [])
                    )[:1500],
                },
            )
        return key

    def download(
        self, chunk: Chunk, dest_dir: Path, *, complete: bool = True
    ) -> bool:
        """Restore a stored chunk's WARCs into `dest_dir`.

        Returns False when the bucket has no matching copy, so the caller crawls
        it. Pass `complete=False` to fetch a partially captured chunk for repair.
        """
        key = object_key(self.zim_name, chunk)
        dest_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".tar.gz") as bundle:
            try:
                self._storage.download_matching_fileobj(
                    key,
                    bundle,
                    meta={
                        "cache_key": cache_key(
                            chunk, self.crawler_version, complete=complete
                        )
                    },
                )
            except Exception:  # noqa: BLE001 - a miss must fall back to crawling
                return False
            bundle.flush()
            bundle.seek(0)
            with tarfile.open(fileobj=bundle, mode="r:gz") as archive:
                for member in archive.getmembers():
                    # Refuse paths that would escape dest_dir: the bundle is ours,
                    # but extracting a tar without checking is how that stops being
                    # true.
                    target = os.path.normpath(os.path.join(dest_dir, member.name))
                    if not target.startswith(str(dest_dir.resolve())) and not (
                        Path(target).resolve().is_relative_to(dest_dir.resolve())
                    ):
                        raise ValueError(f"unsafe path in chunk bundle: {member.name}")
                # Extract only what is missing. The crawler runs as root inside a
                # container, so WARCs already on disk are root-owned and
                # overwriting them raises PermissionError -- which previously
                # escaped into the thread pool and would have killed the run.
                # Skipping them is also correct: a chunk's WARCs are append-only
                # artifacts, so a file of the same name is the same file.
                members = [
                    member
                    for member in archive.getmembers()
                    if not (dest_dir / member.name).exists()
                ]
                archive.extractall(  # noqa: S202 - paths checked above
                    dest_dir, members=members, filter="data"
                )
        return True
