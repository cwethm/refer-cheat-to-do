"""Job files: the queue between the viewer (and the worker itself) and the worker's two lanes.

See docs/slices/worker-2-job-actions.md. A job is a request, never an authority: it is validated like
any other file, and the worker acts only on ids and fixed vocabularies from it.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from .records import RecordError, Timestamp, dump_front_matter, format_id, next_number, set_fields
from .schema import FRONT_MATTER_RE, parse_front_matter, validate_document
from .share import ConflictError, Document, ShareError
from .textutil import iso, parse_timestamp

MAX_ATTEMPTS = 3
MAX_ID_TRIES = 5
ACT_KINDS = ("apply", "reject", "edit")
RUN_KINDS = ("prompt", "inbox")
CACHE_VERSION = 1


class JobFailed(Exception):
    """The job cannot be done and never will be; the reason is shown to the owner."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Retry(Exception):
    """The job could not be done now; it goes back to the queue until its attempts run out."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Outcome:
    reason: str | None = None
    result_id: str | None = None


@dataclass
class Job:
    path: str
    meta: dict
    body: str
    etag: str

    @property
    def id(self) -> str:
        return self.meta["id"]

    @property
    def number(self) -> int:
        return int(self.id.split("-")[1])

    @property
    def kind(self) -> str:
        return self.meta["kind"]

    @property
    def status(self) -> str:
        return self.meta["status"]

    @property
    def attempts(self) -> int:
        return self.meta.get("attempts", 0)


def short_reason(text: str, limit: int = 200) -> str:
    """One printable line with no secrets-bearing detail beyond what the caller passed in."""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in str(text))
    return " ".join(cleaned.split())[:limit]


def parse_job(path: str, document: Document) -> Job | None:
    """A valid job, or None when the file does not validate."""
    try:
        text = document.data.decode("utf-8")
    except UnicodeError:
        return None
    if validate_document(path, text):
        return None
    meta, body = parse_front_matter(text)
    return Job(path, meta, body, document.etag)


def render_job(meta: dict, body: str) -> bytes:
    return (dump_front_matter(meta) + body).encode("utf-8")


def _etag_after_write(share, path: str, etag: str | None) -> str:
    if etag:
        return etag
    document = share.read(path)
    if document is None:
        raise ShareError(f"{path} vanished after a write")
    return document.etag


def create_job(share, fields: dict, body: str, now: datetime) -> Job:
    """Create `jobs/j-NNNN.md` with the next free number. `If-None-Match: *` makes the number unique
    even when the viewer is creating jobs at the same moment; a collision tries the next number."""
    for _ in range(MAX_ID_TRIES):
        number = next_number(share.list("jobs"), "j")
        job_id = format_id("j", number)
        meta = {"schema": 1, "type": "job", "id": job_id, **fields}
        meta.setdefault("created", Timestamp(iso(now)))
        meta.setdefault("updated", Timestamp(iso(now)))
        path = f"jobs/{job_id}.md"
        try:
            etag = share.write(path, render_job(meta, body), if_none_match=True)
        except ConflictError:
            continue
        return Job(path, meta, body, _etag_after_write(share, path, etag))
    raise ConflictError("could not allocate a job id")


def save_job(share, job: Job, changes: dict, now: datetime) -> Job:
    """Rewrite a job with changed fields, guarded by the ETag it was read with."""
    meta = dict(job.meta)
    meta.update(changes)
    meta["updated"] = Timestamp(iso(now))
    etag = share.write(job.path, render_job(meta, job.body), if_match=job.etag)
    return Job(job.path, meta, job.body, _etag_after_write(share, job.path, etag))


def process(share, job: Job, execute, clock, lease_seconds: int) -> Job:
    """Claim a job, run `execute(claimed_job) -> Outcome`, and record the result.

    Retriable failures return the job to the queue until MAX_ATTEMPTS is used up, so `failed` is
    always final. A share or conflict error is not caught: the lease expires and the job is retried.
    """
    attempts = job.attempts + 1
    if attempts > MAX_ATTEMPTS:
        return save_job(
            share, job, {"status": "failed", "lease_until": None, "reason": "gave up after 3 attempts"}, clock()
        )
    now = clock()
    claimed = save_job(
        share,
        job,
        {
            "status": "running",
            "attempts": attempts,
            "lease_until": Timestamp(iso(now + timedelta(seconds=lease_seconds))),
            "reason": None,
        },
        now,
    )
    try:
        outcome = execute(claimed)
        changes = {"status": "done", "reason": outcome.reason, "result_id": outcome.result_id}
    except JobFailed as failure:
        changes = {"status": "failed", "reason": short_reason(failure.reason)}
    except Retry as failure:
        status = "failed" if attempts >= MAX_ATTEMPTS else "queued"
        changes = {"status": status, "reason": short_reason(failure.reason)}
    changes["lease_until"] = None
    return save_job(share, claimed, changes, clock())


def fail_invalid(share, name: str, document: Document, now: datetime) -> None:
    """Mark a queued or running job that does not validate as failed, by changing its status line only."""
    try:
        text = document.data.decode("utf-8")
        match = FRONT_MATTER_RE.match(text)
        meta = yaml.safe_load(match.group(1)) if match else None
    except (UnicodeError, yaml.YAMLError):
        return
    if not isinstance(meta, dict) or meta.get("type") != "job" or meta.get("status") not in ("queued", "running"):
        return
    updated = set_fields(
        text,
        {"status": "failed", "reason": "invalid job", "lease_until": None, "updated": Timestamp(iso(now))},
    )
    with contextlib.suppress(ConflictError, RecordError):
        share.write(f"jobs/{name}", updated.encode("utf-8"), if_match=document.etag)


@dataclass
class Cache:
    """What the lanes already know about job files, keyed by ETag, so an idle minute reads no job.

    A cache only: deleting it costs one full scan.
    """

    path: Path | None = None
    jobs: dict = field(default_factory=dict)
    inbox: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None) -> "Cache":
        cache = cls(path)
        if path is None:
            return cache
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cache
        if isinstance(data, dict) and data.get("version") == CACHE_VERSION:
            if isinstance(data.get("jobs"), dict):
                cache.jobs = data["jobs"]
            if isinstance(data.get("inbox"), dict):
                cache.inbox = data["inbox"]
        return cache

    def save(self) -> None:
        if self.path is None:
            return
        data = json.dumps({"version": CACHE_VERSION, "jobs": self.jobs, "inbox": self.inbox}, sort_keys=True)
        with contextlib.suppress(OSError):
            descriptor, temporary = tempfile.mkstemp(prefix=".cache-", dir=self.path.parent)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                    output.write(data)
                os.replace(temporary, self.path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
                raise

    def remember(self, job: Job) -> None:
        self.jobs[os.path.basename(job.path)] = summarize(job)

    def handled_inbox(self) -> set[tuple[str, str]]:
        return {
            (entry.get("source"), entry.get("source_hash"))
            for entry in self.jobs.values()
            if entry.get("kind") == "inbox"
        }


def summarize(job: Job, etag: str | None = None) -> dict:
    lease = parse_timestamp(job.meta.get("lease_until"))
    return {
        "etag": etag or job.etag,
        "kind": job.kind,
        "status": job.status,
        "attempts": job.attempts,
        "lease_until": iso(lease) if lease else None,
        "source": job.meta.get("source"),
        "source_hash": job.meta.get("source_hash"),
    }


def _actionable(entry: dict, kinds: tuple[str, ...], now: datetime) -> bool:
    if entry.get("kind") not in kinds:
        return False
    if entry.get("status") == "queued":
        return True
    if entry.get("status") == "running":
        lease = parse_timestamp(entry.get("lease_until"))
        return lease is None or lease <= now
    return False


def scan(share, cache: Cache, kinds: tuple[str, ...], now: datetime) -> list[Job]:
    """Jobs of the given kinds that are ready to claim (queued, or running with an expired lease), oldest first."""
    entries = share.list_etags("jobs")
    present = {name for name, _ in entries}
    for gone in set(cache.jobs) - present:
        del cache.jobs[gone]
    ready: list[Job] = []
    for name, etag in entries:
        known = cache.jobs.get(name)
        if known and known.get("etag") == etag and not _actionable(known, kinds, now):
            continue
        document = share.read(f"jobs/{name}")
        if document is None:
            cache.jobs.pop(name, None)
            continue
        job = parse_job(f"jobs/{name}", document)
        if job is None:
            fail_invalid(share, name, document, now)
            cache.jobs[name] = {"etag": etag, "kind": None, "status": "invalid"}
            continue
        cache.jobs[name] = summarize(job, etag)
        if _actionable(cache.jobs[name], kinds, now):
            ready.append(job)
    ready.sort(key=lambda job: job.number)
    return ready
