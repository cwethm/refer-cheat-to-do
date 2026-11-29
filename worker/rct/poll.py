"""Change detection for scheduled reindex (see docs/slices/huginn-1-scheduled-reindex.md).

A scheduler runs `python -m rct poll --webdav`. The poll lists the share, builds a fingerprint of
every file's ETag and reindexes only when it differs from the last successful run. index.json is
never part of the fingerprint, so the worker's own write cannot trigger another run.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .schema import FOLDER_BY_TYPE
from .share import ConfigError

STATE_VERSION = 1


def default_state_file(env=None) -> Path:
    env = os.environ if env is None else env
    configured = env.get("RCT_STATE_FILE")
    if configured:
        return Path(configured)
    return Path.home() / ".local" / "state" / "rct" / "poll.json"


def fingerprint(share) -> str:
    """Hash of every (path, ETag) in the folders reindex reads, plus any skipped unsafe names."""
    lines = []
    for folder in FOLDER_BY_TYPE.values():
        for name, etag in share.list_etags(folder):
            lines.append(f"{folder}/{name}\t{etag}")
    for path in set(getattr(share, "unsafe", [])):
        lines.append(f"!unsafe\t{path}")
    digest = hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()
    return "sha256:" + digest


def load_state(path: Path) -> str | None:
    """Return the saved fingerprint, or None when the file is missing, unreadable or not ours."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("version") != STATE_VERSION:
        return None
    value = state.get("fingerprint")
    return value if isinstance(value, str) else None


def save_state(path: Path, value: str) -> None:
    """Write the state atomically with mode 600."""
    state = {
        "version": STATE_VERSION,
        "fingerprint": value,
        "last_run": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data = (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".poll-", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
    except OSError:
        raise ConfigError("cannot write the state file") from None


@contextlib.contextmanager
def state_lock(path: Path):
    """Yield True when this process holds the poll lock, False when another poll is running.

    Also creates the state folder (mode 700). A folder that cannot be used is a ConfigError,
    raised before any network call.
    """
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path.parent / (path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        raise ConfigError("the state folder is not writable") from None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(descriptor)
