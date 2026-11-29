"""The two worker lanes that work through job files, and the host `apply` / `reject` commands.

`act` is the fast lane: owner actions that need no model (accept, reject, edit). `run` is the model
lane: one job per invocation, thread prompts before inbox notes. They use separate locks, so a slow
model call never delays "mark done". Neither lane changes a human file except through the code
paths in proposals.py and edits.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .answers import execute_prompt
from .edits import execute_edit
from .inbox import execute_inbox, new_note_job
from .jobs import ACT_KINDS, RUN_KINDS, Cache, Job, JobFailed, Outcome, Retry, process, scan
from .llm import LlmConfig
from .proposals import apply_proposal, reject_proposal
from .share import ConflictError, ShareError

ACT_LIMIT = 20
ACT_LEASE_SECONDS = 300
RUN_LEASE_SLACK_SECONDS = 300
EXIT_PRIORITY = {0: 0, 1: 1, 4: 2, 3: 3, 2: 4}


def worst(first: int, second: int) -> int:
    return first if EXIT_PRIORITY[first] >= EXIT_PRIORITY[second] else second


@dataclass
class LaneResult:
    lines: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    code: int = 0
    changed: bool = False

    def escalate(self, code: int) -> None:
        self.code = worst(self.code, code)


def _describe(job: Job) -> str:
    reason = job.meta.get("reason")
    return f"{job.id} {job.kind} {job.status}" + (f": {reason}" if reason else "")


def _process(share, cache: Cache, job: Job, execute, clock, lease: int, result: LaneResult) -> Job | None:
    try:
        done = process(share, job, execute, clock, lease)
    except ConflictError as error:
        result.errors.append(f"conflict on {job.id}: {error}")
        result.escalate(4)
        result.changed = True
        return None
    cache.remember(done)
    result.changed = True
    result.lines.append(_describe(done))
    if done.status == "failed":
        result.escalate(1)
    return done


def act_execute(share, job: Job, clock) -> Outcome:
    if job.kind == "apply":
        return apply_proposal(share, job.meta["target"], clock)
    if job.kind == "reject":
        return reject_proposal(share, job.meta["target"], clock)
    return execute_edit(share, job, clock)


def act_lane(share, cache_path: Path | None, clock, limit: int = ACT_LIMIT) -> LaneResult:
    result = LaneResult()
    cache = Cache.load(cache_path)
    try:
        for job in scan(share, cache, ACT_KINDS, clock())[:limit]:
            _process(share, cache, job, lambda claimed: act_execute(share, claimed, clock), clock, ACT_LEASE_SECONDS, result)
    except ShareError as error:
        result.errors.append(f"share error: {error}")
        result.escalate(3)
    except ConflictError as error:
        result.errors.append(f"conflict: {error}")
        result.escalate(4)
    finally:
        cache.save()
    if not result.lines and not result.errors:
        result.lines.append("idle")
    return result


def run_lane(share, config: LlmConfig, cache_path: Path | None, clock) -> LaneResult:
    result = LaneResult()
    cache = Cache.load(cache_path)
    model_down = False

    def execute(claimed: Job) -> Outcome:
        nonlocal model_down
        try:
            if claimed.kind == "prompt":
                return execute_prompt(share, config, claimed, clock)
            return execute_inbox(share, config, claimed, clock)
        except Retry:
            model_down = True
            raise

    try:
        ready = scan(share, cache, RUN_KINDS, clock())
        prompts = [job for job in ready if job.kind == "prompt"]
        waiting = [job for job in ready if job.kind == "inbox"]
        job = (prompts or waiting or [None])[0] or new_note_job(share, cache, clock)
        if job is None:
            result.lines.append("idle")
        else:
            lease = int(config.timeout * 2) + RUN_LEASE_SLACK_SECONDS
            done = _process(share, cache, job, execute, clock, lease, result)
            if model_down:
                result.errors.append(_describe(done) if done else f"{job.id} could not use LocalAI")
                result.escalate(3)
    except ShareError as error:
        result.errors.append(f"share error: {error}")
        result.escalate(3)
    except ConflictError as error:
        result.errors.append(f"conflict: {error}")
        result.escalate(4)
    finally:
        cache.save()
    return result


def decide(share, verb: str, proposal_id: str, clock) -> LaneResult:
    """Host command: apply or reject one proposal now, without a job file."""
    result = LaneResult()
    action = apply_proposal if verb == "apply" else reject_proposal
    try:
        outcome = action(share, proposal_id, clock)
    except JobFailed as failure:
        result.errors.append(f"refused: {failure.reason}")
        result.escalate(1)
        return result
    except ShareError as error:
        result.errors.append(f"share error: {error}")
        result.escalate(3)
        return result
    except ConflictError as error:
        result.errors.append(f"conflict: {error}")
        result.escalate(4)
        return result
    result.changed = True
    suffix = f" -> {outcome.result_id}" if outcome.result_id and verb == "apply" else ""
    note = f" ({outcome.reason})" if outcome.reason else ""
    result.lines.append(f"{proposal_id} {'accepted' if verb == 'apply' else 'rejected'}{suffix}{note}")
    return result
