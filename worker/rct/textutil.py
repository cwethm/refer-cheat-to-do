"""Small text and time helpers shared by the job, proposal and record code."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .schema import MAX_SLUG, RESERVED_NAMES

CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    """UTC timestamp as used in every front matter field: 2026-11-29T12:00:00Z."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_timestamp(value) -> datetime | None:
    """Accept a datetime or an ISO 8601 string; naive values are taken as UTC."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def sha256_of(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def escape_markers(text: str) -> str:
    """Stop text from forging an `<!-- rct:... -->` marker."""
    return text.replace("<!--", "&lt;!--")


def clean_text(text: str, limit: int) -> str:
    """Normalise newlines and trim. Raises ValueError for control characters, empty or over-long text."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if CONTROL_RE.search(text):
        raise ValueError("control characters")
    if not text:
        raise ValueError("empty text")
    if len(text) > limit:
        raise ValueError(f"over {limit} characters")
    return text


def fence(text: str) -> str:
    """A backtick fence longer than any run of backticks inside the text."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(slug) > MAX_SLUG:
        slug = slug[:MAX_SLUG].rsplit("-", 1)[0] if "-" in slug[:MAX_SLUG] else slug[:MAX_SLUG]
    slug = slug.strip("-")
    return "" if slug in RESERVED_NAMES else slug
