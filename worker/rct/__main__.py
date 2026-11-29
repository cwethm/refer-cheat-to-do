"""Command line: python -m rct validate|reindex <share-root>"""

from __future__ import annotations

import sys
from pathlib import Path

from .index import write_index
from .schema import validate_tree


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("validate", "reindex"):
        print("usage: python -m rct validate|reindex <share-root>", file=sys.stderr)
        return 2
    root = Path(argv[2])
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    if argv[1] == "reindex":
        index = write_index(root)
        print(f"indexed {sum(len(index[k]) for k in ('tasks', 'threads', 'jobs', 'proposals'))} record(s), "
              f"{len(index['problems'])} problem(s)")
        return 1 if index["problems"] else 0
    problems = validate_tree(root)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
