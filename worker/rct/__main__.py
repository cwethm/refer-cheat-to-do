"""Command line.

python -m rct validate <share-root>
python -m rct reindex <share-root>
python -m rct reindex --webdav     (settings from RCT_WEBDAV_* environment variables)
python -m rct poll --webdav        (reindex only when the share changed; for a scheduler)

Exit codes: 0 ok (also "unchanged" and "busy"), 1 ok with problems, 2 usage or config error,
3 share unreachable, 4 write conflict.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .index import write_index
from .poll import default_state_file, fingerprint, load_state, save_state, state_lock
from .schema import validate_tree
from .share import ConfigError, ConflictError, ShareError, share_from_env

USAGE = (
    "usage: python -m rct validate <share-root> | reindex <share-root> | reindex --webdav | poll --webdav"
)


def _reindex(share) -> int:
    try:
        index = write_index(share)
    except ConflictError as error:
        print(f"conflict: {error}; run again", file=sys.stderr)
        return 4
    except ShareError as error:
        print(f"share error: {error}", file=sys.stderr)
        return 3
    count = sum(len(index[k]) for k in ("tasks", "threads", "jobs", "proposals"))
    print(f"indexed {count} record(s), {len(index['problems'])} problem(s)")
    return 1 if index["problems"] else 0


def _poll(share, state_file) -> int:
    try:
        with state_lock(state_file) as acquired:
            if not acquired:
                print("busy")
                return 0
            current = fingerprint(share)
            if load_state(state_file) == current:
                print("unchanged")
                return 0
            code = _reindex(share)
            if code in (0, 1):
                save_state(state_file, current)
            return code
    except ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    except ShareError as error:
        print(f"share error: {error}", file=sys.stderr)
        return 3


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "poll" and argv[2] == "--webdav":
        try:
            share = share_from_env()
        except ConfigError as error:
            print(f"config error: {error}", file=sys.stderr)
            return 2
        return _poll(share, default_state_file())
    if len(argv) == 3 and argv[1] == "reindex" and argv[2] == "--webdav":
        try:
            share = share_from_env()
        except ConfigError as error:
            print(f"config error: {error}", file=sys.stderr)
            return 2
        return _reindex(share)
    if len(argv) != 3 or argv[1] not in ("validate", "reindex"):
        print(USAGE, file=sys.stderr)
        return 2
    root = Path(argv[2])
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    if argv[1] == "reindex":
        return _reindex(root)
    problems = validate_tree(root)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
