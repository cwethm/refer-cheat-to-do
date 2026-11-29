"""Reading and writing record files: front matter, id lookup, and the few edits the worker makes.

The worker never rewrites a human file wholesale. Status changes replace single lines, notes and
answers are appended to the current text, and every result is validated before it is written.
"""

from __future__ import annotations

import re
from datetime import datetime

import yaml

from .schema import FRONT_MATTER_RE, ID_RE, validate_document
from .textutil import iso

FOLDER_BY_PREFIX = {"t": "tasks", "th": "threads", "p": "proposals", "j": "jobs"}


class RecordError(Exception):
    """A record cannot be read or changed safely. The message is a short, secret-free reason."""


class Timestamp(str):
    """A timestamp that is written without quotes."""


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(
    Timestamp, lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:timestamp", str(value))
)
_Dumper.add_representer(
    list, lambda dumper, value: dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=True)
)


def normalise(value):
    """Turn parsed YAML values back into what the dumper writes: datetimes become `Z` timestamps."""
    if isinstance(value, datetime):
        return Timestamp(iso(value))
    if isinstance(value, dict):
        return {key: normalise(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalise(item) for item in value]
    return value


def dump_front_matter(meta: dict) -> str:
    text = yaml.dump(
        normalise(meta), Dumper=_Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True, width=10000
    )
    return f"---\n{text}---\n"


def split_text(text: str) -> tuple[str, int, int]:
    """Return the raw front matter and its (start, end) offsets inside the text."""
    match = FRONT_MATTER_RE.match(text)
    if not match:
        raise RecordError("missing front matter")
    return match.group(1), match.start(1), match.end(1)


def _scalar(value) -> str:
    """One front matter scalar as a single line, or RecordError."""
    if value is None:
        return "null"
    text = yaml.dump(normalise(value), Dumper=_Dumper, width=10000, allow_unicode=True).rstrip("\n")
    if text.endswith("\n..."):
        text = text[:-4]
    if "\n" in text:
        raise RecordError("front matter value must be one line")
    return text


def set_fields(text: str, fields: dict) -> str:
    """Replace (or add) single `key: value` lines in the front matter. Nothing else is touched."""
    raw, start, end = split_text(text)
    for key, value in fields.items():
        line = f"{key}: {_scalar(value)}"
        pattern = re.compile(rf"^{re.escape(key)}:[ \t]*.*$", re.MULTILINE)
        raw = pattern.sub(lambda _: line, raw, count=1) if pattern.search(raw) else raw + "\n" + line
    return text[:start] + raw + text[end:]


def touch_modified(text: str, now: datetime) -> str:
    return set_fields(text, {"modified": Timestamp(iso(now))})


def fenced_block(body: str, heading: str) -> str | None:
    """The first fenced block after a `## heading` line, or None. The closing fence must match the opening."""
    lines = body.split("\n")
    try:
        index = lines.index(f"## {heading}")
    except ValueError:
        return None
    opening = None
    collected: list[str] = []
    for line in lines[index + 1:]:
        if opening is None:
            match = re.fullmatch(r"(`{3,})[A-Za-z]*", line.rstrip())
            if match:
                opening = match.group(1)
            elif line.startswith("## "):
                return None
        elif line.rstrip() == opening:
            return "\n".join(collected)
        else:
            collected.append(line)
    return None


def read_status(text: str) -> str | None:
    try:
        raw, _, _ = split_text(text)
        meta = yaml.safe_load(raw)
    except (RecordError, yaml.YAMLError):
        return None
    return meta.get("status") if isinstance(meta, dict) else None


def number_of(name: str, prefix: str) -> int | None:
    match = re.fullmatch(rf"{re.escape(prefix)}-(\d{{4,}})(?:-.*)?\.md", name)
    return int(match.group(1)) if match else None


def next_number(names: list[str], prefix: str) -> int:
    return max((n for n in (number_of(name, prefix) for name in names) if n is not None), default=0) + 1


def format_id(prefix: str, number: int) -> str:
    return f"{prefix}-{number:04d}"


def find_path(share, record_id: str) -> str | None:
    """Resolve an id to its file path from the folder listing. Raises RecordError when ambiguous."""
    match = ID_RE.match(record_id or "")
    if not match or match.group(1) not in FOLDER_BY_PREFIX:
        return None
    folder = FOLDER_BY_PREFIX[match.group(1)]
    names = [n for n in share.list(folder) if n == f"{record_id}.md" or n.startswith(f"{record_id}-")]
    if len(names) > 1:
        raise RecordError(f"more than one file has id {record_id}")
    return f"{folder}/{names[0]}" if names else None


def append_block(text: str, block: str) -> str:
    """Add a block at the end of the current text, separated by a blank line."""
    body = text if text.endswith("\n") else text + "\n"
    return body + "\n" + block.rstrip("\n") + "\n"


def check_valid(path: str, text: str) -> None:
    problems = validate_document(path, text)
    if problems:
        raise RecordError("the result would not validate: " + problems[0].message)
