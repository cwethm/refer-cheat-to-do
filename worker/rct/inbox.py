"""Inbox notes: find an unprocessed note, and turn it into `create` proposals with the model.

The note is untrusted input and the model is untrusted output; see extract.py for the output
contract. Nothing here creates a task: that happens only when the owner accepts a proposal.
"""

from __future__ import annotations

from datetime import date

from .extract import InvalidOutput, NoteTooLong, extract_tasks
from .jobs import Cache, Job, JobFailed, Outcome, Retry, create_job
from .llm import LlmConfig, LlmError
from .proposals import create_proposal, diff_of, list_by_source_job, supersede_older
from .records import dump_front_matter
from .share import MAX_FILE_BYTES, FileTooLarge, is_safe_name
from .textutil import escape_markers, sha256_of


def _note_hash(share, cache: Cache, path: str, etag: str) -> str:
    """Content hash of a note, read only when its ETag changed since the last run."""
    known = cache.inbox.get(path)
    if known and known.get("etag") == etag:
        return known["hash"]
    try:
        document = share.read(path)
        digest = sha256_of(document.data) if document and len(document.data) <= MAX_FILE_BYTES else None
    except FileTooLarge:
        digest = None
    if digest is None:
        # Too large to read: the ETag still identifies this version, so the owner edits the note to retry.
        digest = sha256_of(etag.encode("utf-8"))
    cache.inbox[path] = {"etag": etag, "hash": digest}
    return digest


def new_note_job(share, cache: Cache, clock) -> Job | None:
    """Create a queued `inbox` job for the first note (by name) that has none for its current content."""
    handled = cache.handled_inbox()
    entries = share.list_etags("inbox")
    present = {f"inbox/{name}" for name, _ in entries}
    for gone in set(cache.inbox) - present:
        del cache.inbox[gone]
    for name, etag in entries:
        path = f"inbox/{name}"
        digest = _note_hash(share, cache, path, etag)
        if (path, digest) in handled:
            continue
        job = create_job(
            share,
            {
                "kind": "inbox",
                "status": "queued",
                "attempts": 0,
                "lease_until": None,
                "by": "worker",
                "source": path,
                "source_hash": digest,
            },
            "",
            clock(),
        )
        cache.remember(job)
        return job
    return None


def _read_note(share, job: Job, config: LlmConfig) -> str:
    source = job.meta["source"]
    parts = source.split("/")
    if len(parts) != 2 or parts[0] != "inbox" or not is_safe_name(parts[1]) or not parts[1].endswith(".md"):
        raise JobFailed("invalid job")
    try:
        document = share.read(source)
    except FileTooLarge:
        raise JobFailed("note too long, split it") from None
    if document is None:
        raise JobFailed("note not found")
    if sha256_of(document.data) != job.meta["source_hash"]:
        raise JobFailed("note changed")
    if len(document.data) > config.max_note_bytes:
        raise JobFailed("note too long, split it")
    try:
        return document.data.decode("utf-8")
    except UnicodeError:
        raise JobFailed("note is not UTF-8 text") from None


def task_content(candidate, source: str) -> str:
    meta: dict = {"schema": 1, "type": "task", "title": candidate.title, "status": "open", "tags": list(candidate.tags)}
    if candidate.due:
        meta["due"] = date.fromisoformat(candidate.due)
    return dump_front_matter(meta) + f"Source note: {escape_markers(source)}\n"


def execute_inbox(share, config: LlmConfig, job: Job, clock) -> Outcome:
    note = _read_note(share, job, config)
    if job.attempts > 1:
        earlier = list_by_source_job(share, job.id)
        if earlier:
            return Outcome(result_id=earlier[0].id)
    try:
        result = extract_tasks(config, note)
    except NoteTooLong:
        raise JobFailed("note too long, split it") from None
    except InvalidOutput:
        raise JobFailed("invalid model output") from None
    except LlmError as error:
        raise Retry(f"LocalAI error: {error}") from None
    # The owner may have edited the note while the model was thinking; that version gets its own job.
    _read_note(share, job, config)
    if not result.tasks:
        return Outcome(reason="no tasks found")
    source = job.meta["source"]
    first = None
    for candidate in result.tasks:
        content = task_content(candidate, source)
        proposal = create_proposal(
            share,
            {
                "title": candidate.title,
                "source_job": job.id,
                "source_note": source,
                "source_hash": job.meta["source_hash"],
                "operation": "create",
                "target_path": "tasks/",
                "base_hash": job.meta["source_hash"],
            },
            content,
            diff_of(content),
            clock(),
        )
        first = first or proposal
    supersede_older(share, source, job.meta["source_hash"], clock)
    return Outcome(result_id=first.id)
