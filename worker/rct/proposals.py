"""Proposal files and the owner's decision on them (apply / reject).

See docs/schema-1.md and docs/slices/worker-2-job-actions.md. A proposal never changes a human file
until it is applied, and applying only creates a new task or appends to the current text of a thread.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .jobs import JobFailed, Outcome, _etag_after_write, MAX_ID_TRIES
from .records import (
    RecordError,
    Timestamp,
    append_block,
    check_valid,
    dump_front_matter,
    fenced_block,
    find_path,
    format_id,
    next_number,
    set_fields,
    touch_modified,
)
from .schema import ID_RE, parse_front_matter, validate_document
from .share import ConflictError, Document, is_safe_name
from .textutil import fence, iso, parse_timestamp, sha256_of, slugify

ANSWER_RE = re.compile(r"<!-- rct:answer id=(a-\d{4,})\b")
PROMPT_RE = re.compile(r"<!-- rct:prompt id=(q-\d{4,})\b")


@dataclass
class Proposal:
    path: str
    meta: dict
    body: str
    etag: str
    text: str

    @property
    def id(self) -> str:
        return self.meta["id"]

    @property
    def status(self) -> str:
        return self.meta["status"]

    @property
    def operation(self) -> str:
        return self.meta["operation"]

    def content(self) -> str:
        block = fenced_block(self.body, "Proposed content")
        if block is None:
            raise JobFailed("invalid proposal")
        return block


def _parse(path: str, document: Document) -> Proposal | None:
    try:
        text = document.data.decode("utf-8")
    except UnicodeError:
        return None
    if validate_document(path, text):
        return None
    meta, body = parse_front_matter(text)
    return Proposal(path, meta, body, document.etag, text)


def load(share, proposal_id: str) -> Proposal:
    try:
        path = find_path(share, proposal_id)
    except RecordError:
        raise JobFailed("invalid proposal") from None
    document = share.read(path) if path else None
    if document is None:
        raise JobFailed("target not found")
    proposal = _parse(path, document)
    if proposal is None:
        raise JobFailed("invalid proposal")
    return proposal


def create_proposal(share, fields: dict, content: str, diff: str, now: datetime) -> Proposal:
    """Write `proposals/p-NNNN.md` with the next free number, `If-None-Match: *`."""
    body = _body(content, diff)
    for _ in range(MAX_ID_TRIES):
        number = next_number(share.list("proposals"), "p")
        proposal_id = format_id("p", number)
        meta = {
            "schema": 1,
            "type": "proposal",
            "id": proposal_id,
            **fields,
            "status": "pending",
            "created": Timestamp(iso(now)),
            "decided_at": None,
            "decided_by": None,
        }
        path = f"proposals/{proposal_id}.md"
        text = dump_front_matter(meta) + body
        try:
            etag = share.write(path, text.encode("utf-8"), if_none_match=True)
        except ConflictError:
            continue
        return Proposal(path, meta, body, _etag_after_write(share, path, etag), text)
    raise ConflictError("could not allocate a proposal id")


def _body(content: str, diff: str) -> str:
    content, diff = content.rstrip("\n"), diff.rstrip("\n")
    inner, outer = fence(content), fence(diff)
    return f"## Proposed content\n\n{inner}markdown\n{content}\n{inner}\n\n## Diff\n\n{outer}diff\n{diff}\n{outer}\n"


def diff_of(content: str) -> str:
    return "\n".join("+ " + line if line else "+" for line in content.rstrip("\n").split("\n"))


def mark(share, proposal: Proposal, fields: dict) -> Proposal:
    """Change decision fields only, as single front matter lines, guarded by the ETag read."""
    text = set_fields(proposal.text, fields)
    etag = share.write(proposal.path, text.encode("utf-8"), if_match=proposal.etag)
    meta = dict(proposal.meta)
    meta.update(fields)
    return Proposal(proposal.path, meta, proposal.body, _etag_after_write(share, proposal.path, etag), text)


def _decided(clock, by: str) -> dict:
    return {"decided_at": Timestamp(iso(clock())), "decided_by": by}


def list_by_source_job(share, job_id: str) -> list[Proposal]:
    found = []
    for name in share.list("proposals"):
        document = share.read(f"proposals/{name}")
        proposal = _parse(f"proposals/{name}", document) if document else None
        if proposal and proposal.meta.get("source_job") == job_id:
            found.append(proposal)
    return found


def supersede_older(share, source_note: str, keep_hash: str, clock) -> int:
    """Mark pending `create` proposals made from an earlier version of a note as superseded."""
    count = 0
    for name in share.list("proposals"):
        document = share.read(f"proposals/{name}")
        proposal = _parse(f"proposals/{name}", document) if document else None
        if (
            proposal
            and proposal.status == "pending"
            and proposal.operation == "create"
            and proposal.meta.get("source_note") == source_note
            and proposal.meta.get("source_hash") != keep_hash
        ):
            try:
                mark(share, proposal, {"status": "superseded", **_decided(clock, "worker")})
                count += 1
            except ConflictError:
                continue
    return count


def apply_proposal(share, proposal_id: str, clock, by: str = "owner") -> Outcome:
    proposal = load(share, proposal_id)
    if proposal.status == "accepted":
        return Outcome(reason="already accepted", result_id=proposal.meta.get("result_id"))
    if proposal.status not in ("pending", "applying"):
        raise JobFailed(f"proposal is {proposal.status}")
    if proposal.operation == "create":
        return _apply_create(share, proposal, clock, by)
    if proposal.operation == "append":
        return _apply_append(share, proposal, clock, by)
    raise JobFailed("unsupported operation")


def reject_proposal(share, proposal_id: str, clock, by: str = "owner") -> Outcome:
    proposal = load(share, proposal_id)
    if proposal.status == "rejected":
        return Outcome(reason="already rejected")
    if proposal.status != "pending":
        raise JobFailed(f"proposal is {proposal.status}")
    reason = None
    if proposal.operation == "append":
        reason = _append_rejection(share, proposal, clock)
    mark(share, proposal, {"status": "rejected", **_decided(clock, by)})
    return Outcome(reason=reason)


def _read_text(share, path: str) -> tuple[Document, str] | None:
    document = share.read(path)
    if document is None:
        return None
    try:
        return document, document.data.decode("utf-8")
    except UnicodeError:
        raise JobFailed("target is not UTF-8 text") from None


def _thread_path(share, proposal: Proposal) -> str | None:
    target = proposal.meta.get("target_id", "")
    match = ID_RE.match(target)
    if not match or match.group(1) != "th":
        raise JobFailed("invalid proposal")
    try:
        return find_path(share, target)
    except RecordError as error:
        raise JobFailed(str(error)) from None


def _append_rejection(share, proposal: Proposal, clock) -> str | None:
    """Keep the owner's question and leave a pointer, so a rejected answer does not erase the prompt."""
    fragment = proposal.content()
    prompt_part = fragment.split("<!-- rct:answer", 1)[0].rstrip()
    prompt = PROMPT_RE.search(prompt_part)
    if not prompt:
        raise JobFailed("invalid proposal")
    note = f"<!-- rct:note prompt={prompt.group(1)} proposal={proposal.id} status=rejected -->"
    path = _thread_path(share, proposal)
    for attempt in (1, 2):
        current = _read_text(share, path) if path else None
        if current is None:
            return "thread not found; nothing was appended"
        document, text = current
        if note in text:
            return None
        updated = touch_modified(append_block(text, f"{prompt_part}\n{note}\n<!-- rct:end -->"), clock())
        try:
            check_valid(path, updated)
            share.write(path, updated.encode("utf-8"), if_match=document.etag)
            return None
        except RecordError as error:
            raise JobFailed(str(error)) from None
        except ConflictError:
            if attempt == 2:
                raise JobFailed("conflict") from None
    return None


def _apply_append(share, proposal: Proposal, clock, by: str) -> Outcome:
    """Append the exchange to the current text of the thread. Never replaces the file."""
    fragment = proposal.content().strip("\n")
    answer = ANSWER_RE.search(fragment)
    if not answer:
        raise JobFailed("invalid proposal")
    path = _thread_path(share, proposal)
    if path is None:
        raise JobFailed("target not found")
    target_id = proposal.meta["target_id"]
    for attempt in (1, 2):
        current = _read_text(share, path)
        if current is None:
            raise JobFailed("target not found")
        document, text = current
        if re.search(rf"<!-- rct:answer id={answer.group(1)}\b", text):
            mark(share, proposal, {"status": "accepted", **_decided(clock, by), "result_id": target_id})
            return Outcome(reason="already applied", result_id=target_id)
        updated = touch_modified(append_block(text, fragment), clock())
        try:
            check_valid(path, updated)
        except RecordError as error:
            raise JobFailed(str(error)) from None
        try:
            etag = share.write(path, updated.encode("utf-8"), if_match=document.etag)
            break
        except ConflictError:
            if attempt == 2:
                raise JobFailed("conflict") from None
    fields = {"status": "accepted", **_decided(clock, by), "result_id": target_id}
    if etag:
        fields["result_etag"] = etag
    mark(share, proposal, fields)
    return Outcome(result_id=target_id)


def build_task(content: str, task_id: str, modified: datetime) -> tuple[str, bytes]:
    """The task file for a `create` proposal: the proposed content plus the allocated id and a modified time."""
    try:
        meta, body = parse_front_matter(content)
    except ValueError:
        raise JobFailed("invalid proposal") from None
    out = {"schema": 1, "type": "task", "id": task_id}
    out.update({key: value for key, value in meta.items() if key not in ("schema", "type", "id", "modified")})
    out["modified"] = Timestamp(iso(modified))
    slug = slugify(str(out.get("title", "")))
    path = f"tasks/{task_id}-{slug}.md" if slug else f"tasks/{task_id}.md"
    text = dump_front_matter(out) + body
    try:
        check_valid(path, text)
    except RecordError as error:
        raise JobFailed(str(error)) from None
    return path, text.encode("utf-8")


def _source_unchanged(share, proposal: Proposal) -> bool:
    note = proposal.meta.get("source_note")
    if not isinstance(note, str):
        return True
    parts = note.split("/")
    if len(parts) != 2 or parts[0] != "inbox" or not is_safe_name(parts[1]):
        return False
    document = share.read(note)
    return document is not None and sha256_of(document.data) == proposal.meta.get("source_hash")


def _apply_create(share, proposal: Proposal, clock, by: str) -> Outcome:
    content = proposal.content()
    if proposal.status == "pending":
        if not _source_unchanged(share, proposal):
            mark(share, proposal, {"status": "stale", **_decided(clock, by)})
            raise JobFailed("stale")
        task_id = format_id("t", next_number(share.list("tasks"), "t"))
        decided = _decided(clock, by)
        path, data = build_task(content, task_id, parse_moment(decided["decided_at"]))
        proposal = mark(
            share,
            proposal,
            {
                "status": "applying",
                **decided,
                "result_id": task_id,
                "result_path": path,
                "result_hash": sha256_of(data),
            },
        )
    else:
        task_id = proposal.meta.get("result_id")
        if not isinstance(task_id, str) or not ID_RE.match(task_id):
            raise JobFailed("invalid proposal")
        path, data = build_task(content, task_id, parse_moment(proposal.meta.get("decided_at")))
        if proposal.meta.get("result_path") != path or proposal.meta.get("result_hash") != sha256_of(data):
            mark(share, proposal, {"status": "stale"})
            raise JobFailed("stale")
    etag = _write_new_task(share, proposal, path, data)
    fields = {"status": "accepted"}
    if etag:
        fields["result_etag"] = etag
    mark(share, proposal, fields)
    return Outcome(result_id=task_id)


def parse_moment(value) -> datetime:
    moment = parse_timestamp(value)
    if moment is None:
        raise JobFailed("invalid proposal")
    return moment


def _write_new_task(share, proposal: Proposal, path: str, data: bytes) -> str | None:
    """Write the task only if the file is new. A file that is already there with our hash means a retry."""
    existing = share.read(path)
    if existing is None:
        task_id = proposal.meta["result_id"]
        taken = [n for n in share.list("tasks") if n == f"{task_id}.md" or n.startswith(f"{task_id}-")]
        if taken:
            mark(share, proposal, {"status": "stale"})
            raise JobFailed("stale")
        try:
            return share.write(path, data, if_none_match=True)
        except ConflictError:
            existing = share.read(path)
    if existing is not None and sha256_of(existing.data) == proposal.meta.get("result_hash"):
        return existing.etag
    mark(share, proposal, {"status": "stale"})
    raise JobFailed("stale")
