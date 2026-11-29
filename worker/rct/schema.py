"""Schema 1 validation for records, jobs and proposals (see docs/schema-1.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import yaml

PREFIX_BY_TYPE = {
    "task": "t",
    "thread": "th",
    "job": "j",
    "proposal": "p",
}
FOLDER_BY_TYPE = {
    "task": "tasks",
    "thread": "threads",
    "job": "jobs",
    "proposal": "proposals",
}
ID_RE = re.compile(r"^(th|t|j|p|q|a)-(\d{4,})$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RESERVED_NAMES = {"con", "prn", "aux", "nul"}
MAX_SLUG = 60
MAX_FRONT_MATTER_BYTES = 16 * 1024

TASK_STATUS = {"open", "doing", "done", "dropped"}
THREAD_STATUS = {"active", "parked", "closed"}
JOB_STATUS = {"queued", "running", "done", "failed", "cancelled"}
JOB_KINDS = {"prompt", "escalate", "inbox", "apply", "reject", "edit"}
JOB_TARGET_PREFIXES = {
    "apply": ("p",),
    "reject": ("p",),
    "edit": ("t", "th"),
    "prompt": ("th",),
    "escalate": ("th",),
}
EDIT_ACTIONS = {"set_status", "append_note"}
JOB_ORIGINS = {"owner", "worker"}
PROPOSAL_STATUS = {"pending", "applying", "accepted", "rejected", "stale", "superseded"}
PROPOSAL_OPERATIONS = {"create", "update", "append"}
AI_POLICIES = {"local", "local+remote"}
PROVIDERS = {"openai", "deepseek", "kilo"}
TARGET_FOLDERS = ("tasks/", "threads/", "inbox/")

FRONT_MATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
MARKER_RE = re.compile(r"<!--\s*rct:(\w+)\b([^>]*?)-->")


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


def parse_front_matter(text: str) -> tuple[dict, str]:
    """Return (front matter, body). Raises ValueError on malformed input."""
    match = FRONT_MATTER_RE.match(text)
    if not match:
        raise ValueError("missing front matter block")
    raw = match.group(1)
    if len(raw.encode("utf-8")) > MAX_FRONT_MATTER_BYTES:
        raise ValueError("front matter too large")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as error:
        raise ValueError(f"invalid YAML: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("front matter must be a mapping")
    return data, text[match.end():]


def _is_iso_date(value) -> bool:
    if isinstance(value, date) and not isinstance(value, datetime):
        return True
    return isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))


def _is_timestamp(value) -> bool:
    if isinstance(value, datetime):
        return True
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _check_id(value, expected_prefix: str | None = None) -> str | None:
    if not isinstance(value, str):
        return "must be a string"
    match = ID_RE.match(value)
    if not match:
        return f"invalid id {value!r}"
    if expected_prefix and match.group(1) != expected_prefix:
        return f"id {value!r} must use prefix {expected_prefix}-"
    return None


def validate_blocks(body: str) -> list[str]:
    """Check exchange structure: a prompt opens an exchange, answers and notes
    belong inside it, and rct:end closes it."""
    errors: list[str] = []
    in_exchange = False
    for match in MARKER_RE.finditer(body):
        kind = match.group(1)
        if kind in ("prompt", "answer") and "id=" not in match.group(2):
            errors.append(f"{kind} marker has no id")
        if kind == "prompt":
            if in_exchange:
                errors.append("prompt starts before the previous exchange ended with rct:end")
            in_exchange = True
        elif kind in ("answer", "note"):
            if not in_exchange:
                errors.append(f"{kind} marker outside an exchange (no preceding prompt)")
        elif kind == "end":
            if not in_exchange:
                errors.append("rct:end with no open exchange")
            in_exchange = False
        else:
            errors.append(f"unknown marker rct:{kind}")
    if in_exchange:
        errors.append("exchange is never closed with rct:end")
    return errors


def validate_document(relative_path: str, text: str) -> list[Problem]:
    """Validate one file. relative_path is relative to the share root."""
    problems: list[Problem] = []

    def fail(message: str) -> None:
        problems.append(Problem(relative_path, message))

    folder = relative_path.split("/", 1)[0]
    if folder == "inbox":
        return problems  # raw notes are unstructured by design

    try:
        meta, body = parse_front_matter(text)
    except ValueError as error:
        fail(str(error))
        return problems

    if meta.get("schema") != 1:
        fail("schema must be 1")
    record_type = meta.get("type")
    if record_type not in PREFIX_BY_TYPE:
        fail(f"unknown type {record_type!r}")
        return problems
    if folder != FOLDER_BY_TYPE[record_type]:
        fail(f"type {record_type} belongs in {FOLDER_BY_TYPE[record_type]}/")

    record_id = meta.get("id")
    id_error = _check_id(record_id, PREFIX_BY_TYPE[record_type])
    if id_error:
        fail(f"id: {id_error}")
    else:
        stem = Path(relative_path).stem
        if not stem.startswith(f"{record_id}-") and stem != record_id:
            fail(f"filename must start with {record_id}-")
        slug = stem[len(record_id) + 1:] if stem != record_id else ""
        if slug:
            if not SLUG_RE.match(slug) or len(slug) > MAX_SLUG:
                fail(f"invalid slug {slug!r}")
            if slug in RESERVED_NAMES:
                fail(f"reserved slug {slug!r}")

    validators = {
        "task": _validate_task,
        "thread": _validate_thread,
        "job": _validate_job,
        "proposal": _validate_proposal,
    }
    for message in validators[record_type](meta):
        fail(message)

    if record_type == "thread":
        for message in validate_blocks(body):
            fail(message)
    return problems


def _validate_common_record(meta: dict) -> list[str]:
    errors = []
    if not isinstance(meta.get("title"), str) or not meta["title"].strip():
        errors.append("title is required")
    tags = meta.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        errors.append("tags must be a list of strings")
    if "modified" in meta and not _is_timestamp(meta["modified"]):
        errors.append("modified must be an ISO 8601 timestamp")
    return errors


def _validate_task(meta: dict) -> list[str]:
    errors = _validate_common_record(meta)
    if meta.get("status") not in TASK_STATUS:
        errors.append(f"status must be one of {sorted(TASK_STATUS)}")
    if "due" in meta and not _is_iso_date(meta["due"]):
        errors.append("due must be YYYY-MM-DD")
    if "thread" in meta:
        problem = _check_id(meta["thread"], "th")
        if problem:
            errors.append(f"thread: {problem}")
    return errors


def _validate_thread(meta: dict) -> list[str]:
    errors = _validate_common_record(meta)
    if meta.get("status") not in THREAD_STATUS:
        errors.append(f"status must be one of {sorted(THREAD_STATUS)}")
    policy = meta.get("ai_policy", "local")
    if policy not in AI_POLICIES:
        errors.append(f"ai_policy must be one of {sorted(AI_POLICIES)}")
    providers = meta.get("ai_providers", [])
    if not isinstance(providers, list) or not set(providers) <= PROVIDERS:
        errors.append(f"ai_providers must be a list drawn from {sorted(PROVIDERS)}")
    elif providers and policy != "local+remote":
        errors.append("ai_providers requires ai_policy local+remote")
    links = meta.get("links", [])
    if not isinstance(links, list):
        errors.append("links must be a list of ids")
    else:
        for link in links:
            problem = _check_id(link)
            if problem:
                errors.append(f"links: {problem}")
    return errors


def _validate_job(meta: dict) -> list[str]:
    errors = []
    kind = meta.get("kind")
    if kind not in JOB_KINDS:
        errors.append(f"kind must be one of {sorted(JOB_KINDS)}")
    if meta.get("status") not in JOB_STATUS:
        errors.append(f"status must be one of {sorted(JOB_STATUS)}")
    for key in ("created", "updated"):
        if not _is_timestamp(meta.get(key)):
            errors.append(f"{key} must be an ISO 8601 timestamp")
    if meta.get("lease_until") is not None and not _is_timestamp(meta["lease_until"]):
        errors.append("lease_until must be a timestamp or null")
    if not isinstance(meta.get("attempts"), int) or meta["attempts"] < 0:
        errors.append("attempts must be a non-negative integer")
    if meta.get("by") is not None and meta["by"] not in JOB_ORIGINS:
        errors.append(f"by must be one of {sorted(JOB_ORIGINS)}")
    if meta.get("reason") is not None and not isinstance(meta["reason"], str):
        errors.append("reason must be text or null")
    if kind in JOB_TARGET_PREFIXES:
        prefixes = JOB_TARGET_PREFIXES[kind]
        problem = _check_id(meta.get("target"))
        if problem:
            errors.append(f"target: {problem}")
        elif ID_RE.match(meta["target"]).group(1) not in prefixes:
            errors.append(f"target of a {kind} job must use prefix {' or '.join(p + '-' for p in prefixes)}")
    if kind in ("prompt", "escalate"):
        problem = _check_id(meta.get("prompt"), "q")
        if problem:
            errors.append(f"prompt: {problem}")
    if kind == "escalate":
        providers = meta.get("providers")
        if not providers or not isinstance(providers, list) or not set(providers) <= PROVIDERS:
            errors.append(f"providers must be a non-empty list drawn from {sorted(PROVIDERS)}")
    if kind == "inbox":
        if not str(meta.get("source", "")).startswith("inbox/"):
            errors.append("source must be a path inside inbox/")
        if not str(meta.get("source_hash", "")).startswith("sha256:"):
            errors.append("source_hash must start with sha256:")
    if kind == "edit":
        errors.extend(_validate_edit(meta))
    if kind == "escalate" or "cost" in meta:
        cost = meta.get("cost")
        if not isinstance(cost, dict) or cost.get("currency") != "USD":
            errors.append("cost must be a mapping with currency USD")
    return errors


def _validate_edit(meta: dict) -> list[str]:
    action = meta.get("action")
    if action not in EDIT_ACTIONS:
        return [f"action must be one of {sorted(EDIT_ACTIONS)}"]
    if action != "set_status":
        return []
    target = meta.get("target")
    match = ID_RE.match(target) if isinstance(target, str) else None
    allowed = TASK_STATUS if match and match.group(1) == "t" else THREAD_STATUS
    errors = [
        f"{key} must be one of {sorted(allowed)}" for key in ("from", "to") if meta.get(key) not in allowed
    ]
    if not errors and meta["from"] == meta["to"]:
        errors.append("from and to must differ")
    return errors


def _validate_proposal(meta: dict) -> list[str]:
    errors = []
    if meta.get("status") not in PROPOSAL_STATUS:
        errors.append(f"status must be one of {sorted(PROPOSAL_STATUS)}")
    operation = meta.get("operation")
    if operation not in PROPOSAL_OPERATIONS:
        errors.append(f"operation must be one of {sorted(PROPOSAL_OPERATIONS)}")
    problem = _check_id(meta.get("source_job"), "j")
    if problem:
        errors.append(f"source_job: {problem}")
    if operation != "create" or "target_id" in meta:
        problem = _check_id(meta.get("target_id"))
        if problem:
            errors.append(f"target_id: {problem}")
    path = meta.get("target_path")
    if not isinstance(path, str) or not path.startswith(TARGET_FOLDERS) or ".." in path.split("/"):
        errors.append(f"target_path must be inside {', '.join(TARGET_FOLDERS)} with no '..'")
    if operation in ("update", "append") and not meta.get("target_etag"):
        errors.append("target_etag is required for update and append")
    if not str(meta.get("base_hash", "")).startswith("sha256:"):
        errors.append("base_hash must start with sha256:")
    if not _is_timestamp(meta.get("created")):
        errors.append("created must be an ISO 8601 timestamp")
    return errors


def validate_tree(root: Path) -> list[Problem]:
    """Validate every Markdown file under a share root, and cross-file rules."""
    problems: list[Problem] = []
    ids: dict[str, str] = {}
    thread_ids: set[str] = set()
    task_threads: list[tuple[str, str]] = []

    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        problems.extend(validate_document(relative, text))
        if relative.startswith("inbox/"):
            continue
        try:
            meta, _ = parse_front_matter(text)
        except ValueError:
            continue
        record_id = meta.get("id")
        if isinstance(record_id, str):
            if record_id in ids:
                problems.append(Problem(relative, f"duplicate id {record_id} (also {ids[record_id]})"))
            ids[record_id] = relative
            if meta.get("type") == "thread":
                thread_ids.add(record_id)
            if meta.get("type") == "task" and isinstance(meta.get("thread"), str):
                task_threads.append((relative, meta["thread"]))

    for relative, thread_id in task_threads:
        if thread_id not in thread_ids:
            problems.append(Problem(relative, f"thread {thread_id} does not exist"))
    return problems
