"""Build index.json from a local share folder (see docs/slices/viewer-1-read-only-viewer.md)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path

from .schema import FOLDER_BY_TYPE, parse_front_matter, validate_document

INDEX_KEYS = {"task": "tasks", "thread": "threads", "job": "jobs", "proposal": "proposals"}
COMMON = ("id", "type", "title", "status", "tags", "modified")
EXTRA = {
    "task": ("due", "thread"),
    "thread": ("links", "ai_policy"),
    "job": ("kind", "target", "attempts"),
    "proposal": ("target_id", "target_path", "operation", "created"),
}


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def build_index(root: Path) -> dict:
    """Return the index for a share root. Invalid files are listed under problems."""
    index: dict = {"schema": 1, "tasks": [], "threads": [], "jobs": [], "proposals": [], "problems": []}
    for folder in FOLDER_BY_TYPE.values():
        for path in sorted((root / folder).glob("*.md")):
            relative = path.relative_to(root).as_posix()
            data = path.read_bytes()
            text = data.decode("utf-8", errors="replace")
            problems = validate_document(relative, text)
            if problems:
                index["problems"].extend({"path": p.path, "message": p.message} for p in problems)
                continue
            meta, _ = parse_front_matter(text)
            record_type = meta["type"]
            entry = {key: _plain(meta[key]) for key in COMMON + EXTRA[record_type] if key in meta}
            entry.setdefault("tags", [])
            entry["path"] = relative
            entry["etag"] = "sha256:" + hashlib.sha256(data).hexdigest()
            index[INDEX_KEYS[record_type]].append(entry)
    return index


def write_index(root: Path) -> dict:
    index = build_index(root)
    (root / "index.json").write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return index
