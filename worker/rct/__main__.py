"""Command line.

python -m rct validate <share-root>
python -m rct reindex <share-root>
python -m rct reindex --webdav     (settings from RCT_WEBDAV_* environment variables)
python -m rct poll --webdav        (reindex only when the share changed; for a scheduler)
python -m rct extract --file NOTE.md  (dry run: ask LocalAI for tasks, print them, write nothing;
                                       settings from RCT_LLM_* environment variables)
python -m rct act --webdav         (fast lane: carry out queued apply / reject / edit jobs; no model)
python -m rct run --webdav         (model lane: one queued prompt job, else one inbox note)
python -m rct apply P-0007 --webdav   (host command: accept one proposal now)
python -m rct reject P-0007 --webdav  (host command: reject one proposal now)

Exit codes: 0 ok (also "unchanged", "idle" and "busy"), 1 ok with problems (or a note, reply or job
that was refused or failed), 2 usage or config error, 3 share or LocalAI unreachable, 4 write conflict.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .extract import InvalidOutput, NoteTooLong, extract_tasks
from .index import write_index
from .lanes import act_lane, decide, run_lane, worst
from .llm import LlmError, llm_from_env
from .poll import default_state_file, fingerprint, load_state, save_state, state_lock
from .schema import validate_tree
from .share import ConfigError, ConflictError, ShareError, share_from_env
from .textutil import utcnow

USAGE = (
    "usage: python -m rct validate <share-root> | reindex <share-root> | reindex --webdav | poll --webdav"
    " | extract --file NOTE.md | act --webdav | run --webdav | apply P-ID --webdav | reject P-ID --webdav"
)
PROPOSAL_ID_RE = re.compile(r"^p-\d{4,}$")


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


def _poll(share, state_file, force=False) -> int:
    try:
        with state_lock(state_file) as acquired:
            if not acquired:
                print("busy")
                return 0
            current = fingerprint(share)
            if not force and load_state(state_file) == current:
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


def _lane(share, name: str, state_file: Path, runner) -> int:
    """Run one lane under its own lock, then let the poll logic reindex if the lane changed anything."""
    try:
        with state_lock(state_file.parent / name) as acquired:
            if not acquired:
                print("busy")
                return 0
            result = runner(state_file.parent / f"{name}-cache.json")
    except ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    for line in result.lines:
        print(line)
    for line in result.errors:
        print(line, file=sys.stderr)
    code = result.code
    if result.changed:
        # Nextcloud keeps the same ETag for two writes in one second, so a poll that indexed the job as
        # `running` can see an unchanged fingerprint after the lane wrote `done`. Reindex regardless.
        code = worst(code, _poll(share, state_file, force=True))
    return code


def _timing(number: int, reply) -> str:
    tokens = reply.completion_tokens
    speed = f", {tokens / reply.seconds:.2f} tokens/s" if tokens and reply.seconds > 0 else ""
    usage = f", {reply.prompt_tokens} prompt + {tokens} output tokens" if tokens is not None else ""
    return f"attempt {number}: {reply.seconds:.1f}s{usage}{speed}, finish={reply.finish_reason or '?'}"


def _extract(note_file: Path) -> int:
    """Dry run for the model bake-off: nothing is written anywhere."""
    try:
        config = llm_from_env()
    except ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    try:
        if not note_file.is_file():
            raise OSError
        with note_file.open("rb") as handle:
            raw = handle.read(config.max_note_bytes + 1)
        if len(raw) > config.max_note_bytes:
            print(f"refused: note is over {config.max_note_bytes} bytes; split it", file=sys.stderr)
            return 1
        note = raw.decode("utf-8")
    except (OSError, UnicodeError):
        print(f"cannot read {note_file} as a UTF-8 text file", file=sys.stderr)
        return 2
    try:
        result = extract_tasks(config, note)
    except NoteTooLong as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    except InvalidOutput as error:
        print("the model's reply was invalid twice: " + "; ".join(error.reasons), file=sys.stderr)
        for number, reply in enumerate(error.replies, 1):
            print(_timing(number, reply), file=sys.stderr)
        return 1
    except LlmError as error:
        print(f"LocalAI error: {error}", file=sys.stderr)
        return 3
    print(f"model {config.model}")
    for number, task in enumerate(result.tasks, 1):
        print(f"{number}. {task.title}  [due: {task.due or '-'}] [tags: {', '.join(task.tags) or '-'}]")
    if not result.tasks:
        print("no tasks found")
    for number, reply in enumerate(result.replies, 1):
        print(_timing(number, reply))
    print(f"total {sum(r.seconds for r in result.replies):.1f}s; dry run, nothing was written")
    return 0


def _webdav_command(argv: list[str]) -> int | None:
    """act, run, apply and reject, all against the WebDAV share. None when argv is not one of them."""
    command, rest = argv[1] if len(argv) > 1 else "", argv[2:]
    if command in ("act", "run") and rest == ["--webdav"]:
        proposal = None
    elif command in ("apply", "reject") and len(rest) == 2 and rest[1] == "--webdav":
        proposal = rest[0].lower()
        if not PROPOSAL_ID_RE.match(proposal):
            print("the proposal id must look like p-0007", file=sys.stderr)
            return 2
    else:
        return None
    try:
        share = share_from_env()
        config = llm_from_env() if command == "run" else None
    except ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    state_file = default_state_file()
    if command == "act":
        return _lane(share, "act", state_file, lambda cache: act_lane(share, cache, utcnow))
    if command == "run":
        return _lane(share, "run", state_file, lambda cache: run_lane(share, config, cache, utcnow))
    return _lane(share, "act", state_file, lambda cache: decide(share, command, proposal, utcnow))


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "extract" and argv[2] == "--file":
        return _extract(Path(argv[3]))
    handled = _webdav_command(argv)
    if handled is not None:
        return handled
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
