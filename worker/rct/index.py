"""Build index.json from a local share folder (see docs/slices/viewer-1-read-only-viewer.md)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from .share import MAX_FILE_BYTES, LocalShare, ShareError
from .schema import FOLDER_BY_TYPE, parse_front_matter, validate_document
from .textutil import parse_timestamp, utcnow

JOB_RETENTION = timedelta(days=14)

INDEX_KEYS = {"task": "tasks", "thread": "threads", "job": "jobs", "proposal": "proposals"}
COMMON = ("id", "type", "title", "status", "tags", "modified")
EXTRA = {
    "task": ("due", "thread"),
    "thread": ("links", "ai_policy"),
    "job": ("kind", "target", "attempts", "created", "updated", "reason", "action", "result_id"),
    "proposal": ("target_id", "target_path", "operation", "created", "source_job", "decided_at", "result_id"),
}


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _expired(meta: dict, now: datetime) -> bool:
    """A finished job drops out of the index after the retention period (the file stays on the share)."""
    if meta.get("type") != "job" or meta.get("status") in ("queued", "running"):
        return False
    updated = parse_timestamp(meta.get("updated"))
    return updated is not None and now - updated > JOB_RETENTION


def build_index(source) -> dict:
    """Return the index for a Share (or a local folder path). Invalid files are listed under problems."""
    share = LocalShare(source) if isinstance(source, (str, Path)) else source
    now = utcnow()
    index: dict = {"schema": 1, "tasks": [], "threads": [], "jobs": [], "proposals": [], "problems": []}
    for folder in FOLDER_BY_TYPE.values():
        for name in share.list(folder):
            relative = f"{folder}/{name}"
            document = share.read(relative)
            if document is None:
                index["problems"].append({"path": relative, "message": "file disappeared during the run"})
                continue
            data = document.data
            text = data.decode("utf-8", errors="replace")
            problems = validate_document(relative, text)
            if problems:
                index["problems"].extend({"path": p.path, "message": p.message} for p in problems)
                continue
            meta, _ = parse_front_matter(text)
            if _expired(meta, now):
                continue
            record_type = meta["type"]
            entry = {key: _plain(meta[key]) for key in COMMON + EXTRA[record_type] if key in meta}
            entry.setdefault("tags", [])
            entry["path"] = relative
            entry["etag"] = "sha256:" + hashlib.sha256(data).hexdigest()
            index[INDEX_KEYS[record_type]].append(entry)
    for path in getattr(share, "unsafe", []):
        index["problems"].append({"path": path, "message": "unsafe file name skipped"})
    index["problems"].sort(key=lambda p: (p["path"], p["message"]))
    return index


def render_index(index: dict) -> bytes:
    return (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8")


def write_index(source) -> dict:
    """Build the index and write index.json only when it differs, guarded by the ETag read first.

    Raises ConflictError if the stored file changed during the run.
    """
    share = LocalShare(source) if isinstance(source, (str, Path)) else source
    existing = share.read("index.json")
    index = build_index(share)
    data = render_index(index)
    if len(data) > MAX_FILE_BYTES:
        raise ShareError("index.json exceeds the supported size limit")
    if existing is not None and existing.data == data:
        return index
    if existing is None:
        share.write("index.json", data, if_none_match=True)
    else:
        share.write("index.json", data, if_match=existing.etag)
    return index
