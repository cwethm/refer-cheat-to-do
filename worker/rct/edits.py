"""Owner edits to a task or thread, carried out from `edit` jobs.

Only two things can happen: one `status:` line changes to a value valid for the record type (and only
if it still equals `from`), or one escaped quoted note is appended. Everything else in the file is
left byte for byte as it was.
"""

from __future__ import annotations

from .jobs import Job, JobFailed, Outcome
from .records import RecordError, append_block, check_valid, find_path, read_status, set_fields, touch_modified
from .share import ConflictError
from .textutil import clean_text, escape_markers

MAX_NOTE = 2000


def execute_edit(share, job: Job, clock) -> Outcome:
    try:
        path = find_path(share, job.meta["target"])
    except RecordError as error:
        raise JobFailed(str(error)) from None
    if path is None:
        raise JobFailed("target not found")
    if job.meta["action"] == "set_status":
        return _set_status(share, job, path, clock)
    return _append_note(share, job, path, clock)


def _read(share, path: str):
    document = share.read(path)
    if document is None:
        raise JobFailed("target not found")
    try:
        return document, document.data.decode("utf-8")
    except UnicodeError:
        raise JobFailed("target is not UTF-8 text") from None


def _write_checked(share, path: str, change, clock) -> Outcome:
    """Read, apply `change(text) -> (new_text, outcome)`, validate, write with If-Match; retry once on 412."""
    for attempt in (1, 2):
        document, text = _read(share, path)
        updated, outcome = change(text)
        if updated is None:
            return outcome
        final = touch_modified(updated, clock())
        try:
            check_valid(path, final)
            share.write(path, final.encode("utf-8"), if_match=document.etag)
            return outcome
        except RecordError as error:
            raise JobFailed(str(error)) from None
        except ConflictError:
            if attempt == 2:
                raise JobFailed("conflict") from None
    raise JobFailed("conflict")  # pragma: no cover


def _set_status(share, job: Job, path: str, clock) -> Outcome:
    wanted_from, wanted_to = job.meta["from"], job.meta["to"]

    def change(text: str):
        current = read_status(text)
        if current == wanted_to:
            return None, Outcome(reason=f"already {wanted_to}", result_id=job.meta["target"])
        if current != wanted_from:
            raise JobFailed("stale")
        return set_fields(text, {"status": wanted_to}), Outcome(result_id=job.meta["target"])

    return _write_checked(share, path, change, clock)


def format_note(text: str, day: str) -> str:
    lines = escape_markers(text).split("\n")
    quoted = [f"> note {day}: {lines[0]}"] + [f"> {line}".rstrip() for line in lines[1:]]
    return "\n".join(quoted)


def _append_note(share, job: Job, path: str, clock) -> Outcome:
    try:
        text = clean_text(job.body, MAX_NOTE)
    except ValueError:
        raise JobFailed("invalid job") from None
    note = format_note(text, clock().strftime("%Y-%m-%d"))

    def change(current: str):
        # A retry after a crash may find the note already written by the interrupted attempt.
        if job.attempts > 1 and current.rstrip("\n").endswith(note):
            return None, Outcome(reason="already added", result_id=job.meta["target"])
        return append_block(current, note), Outcome(result_id=job.meta["target"])

    return _write_checked(share, path, change, clock)
