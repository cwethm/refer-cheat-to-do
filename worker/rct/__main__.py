"""Command line: python -m rct validate <share-root>"""

from __future__ import annotations

import sys
from pathlib import Path

from .schema import validate_tree


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] != "validate":
        print("usage: python -m rct validate <share-root>", file=sys.stderr)
        return 2
    root = Path(argv[2])
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    problems = validate_tree(root)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
