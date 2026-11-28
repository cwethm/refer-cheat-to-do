# File schema 1 (PROPOSED)

Status: **proposed**. It becomes frozen after the Phase 1 sample files and viewer have been built
against it and nothing needed to change. Reviewed by the owner and by an external AI review; the
review's corrections are included here.

## General rules

- Every file is Markdown with one YAML front-matter block at the top. Only the first block is
  parsed; YAML is loaded with a safe loader; front matter is size-limited.
- Every file has `schema: 1`. Readers **ignore unknown fields**, which is what makes later additive
  changes safe. The `schema` value is per file.
- Filenames are `<id>-<slug>.md`, where `<id>` includes its prefix (`t-0042-fix-roof.md`). The
  front-matter `id` must equal the filename's id; a mismatch is a validation error and is never
  auto-repaired.
- Slugs: lowercase ASCII, hyphens, maximum 60 characters, no reserved names or trailing dots or
  spaces (Nextcloud sync clients run on Windows and macOS). A slug change never changes the id.
- Dates: `due` is `YYYY-MM-DD`. Timestamps are ISO 8601 with offset or `Z`.
- **One writer per file class.** The viewer only creates job files. The worker is the only writer of
  records, proposals, job status, indexes, and the spend ledger. The ETag logic therefore lives in
  one place.

## Identifiers

| Thing | Prefix | Example |
| --- | --- | --- |
| Task | `t-` | `t-0042` |
| Thread | `th-` | `th-0007` |
| Job | `j-` | `j-0310` |
| Proposal | `p-` | `p-0051` |
| Prompt | `q-` | `q-0310` |
| Answer | `a-` | `a-0310` |

- Parse longest prefix first (`th-` before `t-`).
- Zero-padded to four digits; widened automatically past 9999. `t-1` and `t-0001` may not coexist.
- Each prefix has its own counter. A proposal is not numbered after its job, because one job (for
  example inbox processing) can yield several proposals.
- **Next id = highest existing id of that prefix + 1**, allocated under a worker lock. There is no
  authoritative `ids.json`; losing a derived cache can never lose identity.
- A human who creates a file by hand either gives it an id, or drops it in `inbox/`. The worker never
  adds an id to a human file in place; it writes a proposal to move the inbox file into `tasks/` or
  `threads/` with an allocated id.

## Folders and who watches them

```
tasks/  threads/        records (human-owned; changed only by accepted proposals)
inbox/                  unnumbered raw notes
proposals/              machine-made changes awaiting review (worker-written)
jobs/                   job files (viewer creates; worker updates status)
jobs/spend-YYYY-MM.json monthly spend ledger (worker-owned)
index.json, index.jsonld  derived, rebuildable, never hand-edited
```

Huginn watches **`jobs/` and `inbox/` only**. It ignores jobs whose status is not `queued`. The
worker's writes to `proposals/`, `tasks/`, `threads/`, and indexes cannot trigger it. Stale
`running` jobs are recovered by lease expiry.

## Records

Task:

```yaml
schema: 1
type: task
id: t-0042
title: Draft community meeting agenda
status: open          # open | doing | done | dropped
due: 2026-12-05       # optional
tags: [meetings, outreach]
thread: th-0007       # optional
modified: 2026-11-28T13:00:00-07:00
```

Thread:

```yaml
schema: 1
type: thread
id: th-0007
title: Mutual aid models
status: active        # active | parked | closed
tags: [research]
ai_policy: local      # local | local+remote   (every thread starts local)
ai_providers: []      # allowed when local+remote: openai, deepseek, kilo
links: [t-0042]       # other records, by id
modified: 2026-11-28T13:00:00-07:00
```

`kilo` is for coding-specific threads only. The body is free Markdown plus exchange blocks (below).

## Exchange blocks in a thread body

```markdown
<!-- rct:prompt id=q-0310 job=j-0310 by=owner at=2026-11-28T12:00:00Z -->
the prompt text
<!-- rct:answer id=a-0310 prompt=q-0310 job=j-0310 by=localai model=qwen2.5-3b status=accepted at=2026-11-28T12:01:00Z -->
the answer text
<!-- rct:end -->
```

- An exchange is one prompt followed by its answers and notes, closed by a single `rct:end`; it never
  runs "until the next marker". An answer or note outside an exchange, or a prompt before the
  previous exchange ended, is a validation error.
- The worker escapes any `<!-- rct:` sequence found in prompt text or model output, so a model or a
  pasted text cannot forge an accepted answer.
- The prompt stays in the thread even when every answer is rejected; a rejected answer leaves a
  pointer line: `<!-- rct:note prompt=q-0310 proposal=p-0051 status=rejected -->`.
- Appending an accepted answer is a write to a human file, so it follows the same rules as any
  proposal (ETag guarded; a conflict marks the proposal stale).
- **To verify in Phase 1:** that HTML comments survive Nextcloud's editors and the viewer's sanitiser.
  If they do not, switch to visible fenced blocks or sentinel lines; the rest of the design is
  unaffected.

## Job files

`jobs/j-0310-<slug>.md`, created by the viewer, updated only by the worker.

```yaml
schema: 1
type: job
id: j-0310
kind: prompt | escalate | inbox | apply
target: th-0007        # record id; absent for inbox
prompt: q-0310         # prompt and escalate only
providers: [openai]    # escalate only
status: queued         # queued | running | done | failed | cancelled
created: 2026-11-28T12:00:00Z
updated: 2026-11-28T12:00:05Z
lease_until: null      # set while running; expiry returns the job to queued
attempts: 0
cost: {currency: USD, estimate: 0.02, reserved: 0.02, actual: null}
```

- Transitions: `queued -> running -> done | failed | cancelled`; an expired lease returns a
  `running` job to `queued`. The job id is the idempotency key.
- `kind: apply` carries the id of an accepted proposal: the viewer records the owner's decision by
  creating an apply job, and the worker performs the write.
- `reindex` is a scheduled worker command run by Huginn, not a job file.
- What was sent to each provider is logged in the body under `## Log`, as JSON Lines in a fenced
  block (not in YAML). API keys are never written.

## Proposal files

`proposals/p-0051-<slug>.md`, written only by the worker.

```yaml
schema: 1
type: proposal
id: p-0051
source_job: j-0310
operation: create | update | append
target_id: th-0007
target_path: threads/th-0007-mutual-aid-models.md
target_etag: "abc123"  # absent for create
base_hash: sha256:...
status: pending        # pending | applying | accepted | rejected | stale | superseded
created: 2026-11-28T12:01:00Z
decided_at: null
decided_by: null
result_etag: null
```

Body, in fixed sections: `## Proposed content` (the **full** new file in a fenced block, which is
what is applied), `## Diff` (a review aid only), `## Comparison` (one subsection per provider, for
escalations), `## Synthesis`. Only *Proposed content* is ever written.

Rules:
- Proposals target the record **id**. `target_path` is the location at proposal time; on apply the
  path is re-resolved from the id, and must normalise under `tasks/`, `threads/`, or `inbox/`
  (no path traversal from AI-generated paths).
- Apply order: write the target with `If-Match: target_etag`, then mark the proposal `accepted` with
  `result_etag`. A scan reconciles a crash between the two steps; `result_etag` makes retry
  idempotent. A conflict marks the proposal `stale`, never forced.
- A newer proposal on the same target marks older pending ones `superseded`.
- Validation happens before a proposal is written: the whole resulting file validates, the base hash
  matches, paths are allowed, markers are escaped, and answer length and encoding are capped.

## Spend ledger

`jobs/spend-YYYY-MM.json`, worker-owned, written under a lock. A job reserves its estimate first:
`spent + reserved + estimate <= cap` (US$10 combined) or it is refused. On completion the actual
cost, provider, model and currency replace the reservation. A warning shows at 80%.

## RDF mapping

Front-matter fields map to `rct:` and Dublin Core terms (see the plan). `index.jsonld` is generated
from the same source as `index.json`. Pending proposals and running jobs are included in the index
so the viewer can list them.

## Recurrence (deferred)

Not in schema 1; `due` is one date. If added, it needs defined rules (weekday anchor, month-end
handling, roll from due date or completion date, timezone), so the shape is decided then, not now.

## Retention and privacy

Jobs and proposals are audit records and are not deleted. Because they copy thread content, they
inherit the thread's access rules, and Nextcloud versioning and backups apply to them.
