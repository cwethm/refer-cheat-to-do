# Slice L1: LocalAI proposes tasks from inbox notes

## Status

Approved. In progress: the `extract` dry run (item 1 below) is built; `run`, `apply` and `reject`
follow after the model comparison. Follows `development-slice-protocol.md`. Governed by
`docs/plan-nextcloud-huginn.md` (Phase 5) and `docs/schema-1.md` (proposed; amendments in 5.7).
Single user for now. Builds on W1 (worker, `Share`), H1 (Huginn, lock and exit-code conventions).

## 5.1 Slice name

Inbox note to task proposals: a worker `extract` and `run` command, a LocalAI client, and
`apply` / `reject` (L1).

## 5.2 Objective

The owner drops a rough note in `inbox/`. A local model reads it and proposes tasks. The owner
reviews each proposal and accepts or rejects it. Nothing the model says is ever written to a task
file without that decision. This is the first use of LocalAI, so it is also where the model gets
chosen, on evidence, not by guessing.

## 5.3 User-visible outcome

1. The owner saves a note such as `inbox/2026-12-01-call-notes.md` in Nextcloud.
2. Within a few minutes the viewer's **Proposals** list (read-only today) shows one pending
   proposal per task the model found, each with the full text that would be written.
3. The owner accepts or rejects each. In this slice that is a command on the automation host
   (`rct apply p-0051` / `rct reject p-0051`). Buttons in the viewer are the next slice (V2).
4. An accepted proposal becomes a normal task file with an allocated id. A rejected one never
   reappears unless the note is edited.

## 5.3a Hardware this slice is designed for

LocalAI runs alone on a separate machine: 8 CPU cores, 23 GB RAM, no GPU, 551 GB free disk
(reported by the owner). Consequences that shape the design:

- **The model being tried is `qwen3.8-27b-jumbo-fusion-q4`.** Qwen3.8-27B is a *dense* 27B model
  (no mixture-of-experts shortcut), so every generated token reads the whole model from memory.
  "jumbo-fusion" appears to be a custom variant; the contract does not assume anything about it
  beyond its name, and the bake-off measures it.
- **It fits, tightly, and it will be slow.** A 27B model at Q4 is roughly 16 to 17 GB, against
  22 GB available, so there is little spare RAM for anything else on that machine, and swapping
  would make it unusable. On 8 CPU cores with no GPU, an unmeasured expectation is on the order of
  1 to 2 tokens/s for output and a few to a few tens of tokens/s to read the prompt. That means
  **several minutes per note** (for example, a 1,000-token note plus a 300-token answer is
  about 5 minutes). **These are estimates; the `extract` dry run (5.4.1) measures the real
  numbers**, and the bake-off compares this model against a smaller one (5.6).
- RAM is the tight limit for this model and **time per note is the working limit.** The model is
  chosen for the best result that is still tolerable in the background. Extraction of a few task
  titles is a small job that smaller models often do well, so the 27B has to earn its cost.
- Qwen3-family models can emit long hidden "thinking" text before the answer. On this hardware
  that could cost minutes. Thinking is turned off for this job (the request or the model's
  template setting, whichever LocalAI honours for this model), and output is capped. The dry run
  reports how many tokens were spent so any leak is visible.
- Work is **asynchronous, one job at a time**, with a long request timeout. No part of the viewer
  ever waits on the model.
- Input and output are capped (5.4.3) so one note cannot occupy the machine for minutes.
- LocalAI answers one request at a time on this machine; the worker never sends two in parallel.

## 5.4 Included scope

1. **`python -m rct extract --file NOTE.md` (dry run).** Sends one local file to LocalAI, prints
   the validated task candidates and the timing (seconds, tokens and tokens/s per attempt; the
   request is not streamed, so time to first output is not measured). It writes nothing to
   Nextcloud. `bin/rct-extract.sh NOTE.md` runs it with the env file. This is the model bake-off
   tool: the owner runs about 10
   real notes through each candidate model and compares quality and speed. It ships first and can
   be used before the rest exists. Built: `RCT_LLM_JSON_MODE=off` is the escape hatch for a backend
   that rejects `response_format`; a reply may be wrapped in a code fence; more than 10 tasks, more
   than 5 tags per task, an unknown field or a bad date makes the reply invalid (retried once).
2. **LocalAI client.** One OpenAI-compatible `POST /v1/chat/completions` request, settings in the
   env file: `RCT_LLM_URL`, `RCT_LLM_MODEL`, optional `RCT_LLM_KEY_FILE` (mode 600),
   `RCT_LLM_TIMEOUT` (default 1800 s, sized for a 27B model on CPU), `RCT_LLM_MAX_TOKENS`
   (default 400, enough for 10 short tasks). The request asks for JSON constrained to the schema
   below (LocalAI's JSON or grammar support, whichever the chosen backend honours) and for
   thinking to be off. The worker **validates the reply itself** whatever the server promised,
   and retries once on invalid output, then fails the job. A job's lease lasts the request
   timeout plus 5 minutes, so a slow but healthy call is never mistaken for a crash.
3. **Input and output limits.** A note longer than `RCT_LLM_MAX_NOTE_BYTES` (default 4096) is not
   truncated silently: its job fails with a visible reason ("note too long, split it"). Output:
   at most 10 tasks per note.
4. **Model output contract.** The model returns only
   `{"tasks": [{"title": str, "due": "YYYY-MM-DD" | null, "tags": [str]}]}`. It never produces
   front matter, ids, paths, status, timestamps or Markdown structure. The worker builds the task
   file from those three fields (`schema: 1`, `type: task`, `status: open`, `modified: now`) and
   then runs the same validator the reindex uses. Titles are capped at 120 characters, tags are
   lowercased and must match the slug rule, `due` must be a real date. A `due` survives only when
   the note itself contains that date written as `YYYY-MM-DD`; otherwise the worker sets it to
   null, because a real run showed the model inventing dates (Tuesday became 2023-11-14). Any
   `<!-- rct:` sequence in model output is escaped.
5. **`python -m rct run --webdav`.** One bounded unit of work per invocation, guarded by the same
   kind of lock as `poll` (a second run while one is working prints `busy`, exit 0):
   1. List `inbox/`. For each note (name, ETag), derive the idempotency key
      `inbox:<path>:<content hash>`. If a job with that key exists (any status except `failed`
      with attempts left), skip it.
   2. Take the oldest new note, create its job file (`kind: inbox`, `status: queued`), mark it
      `running` with a lease, call the model, write one proposal per task
      (`operation: create`, `source_note` and the note's hash recorded), mark the job `done`.
      Failure marks the job `failed` with a reason and `attempts + 1`; at most 3 attempts, then it
      stays failed until the note is edited.
   3. Stop after one job (`--max-jobs`, default 1). The next scheduled run takes the next note.
   An expired lease on a `running` job returns it to `queued` (a crash never loses a note).
6. **`python -m rct apply P` / `reject P`.** `apply` re-reads the proposal, checks it is still
   `pending` and its note hash still matches, **allocates the task id now** (highest existing + 1
   under the worker lock), writes `tasks/<id>-<slug>.md` with `If-None-Match: *`, then marks the
   proposal `accepted` with `result_id`/`result_etag`. A reply of "already exists" marks it
   `stale`, never overwritten. `reject` marks it `rejected`. Both are idempotent. *Amended by W2
   (`docs/slices/worker-2-job-actions.md`): the apply is made idempotent by recording `result_id`
   before the write, job and proposal files are named by id only, and the viewer asks for apply and
   reject through job files carried out by `act`. The commands stay available on the host.*
7. **Huginn.** One more Shell Command Agent, "RCT run", every 5 minutes, running a fixed wrapper
   `worker/bin/rct-run.sh` (same rules as `rct-poll.sh`: root-owned env file, fixed path, no
   `{{ }}`). `poll` stays fast and never calls the model; the two agents never block each other.
   Its failures feed the existing failure trigger and hourly digest. Huginn waits for the command,
   so a multi-minute run occupies one Huginn job worker for that time; overlapping starts exit at
   once with `busy`. The setup doc records what to check (that `poll` still runs on time while a
   model call is in progress) and, if it does not, to lengthen the `run` interval.
8. **Docs.** README and `docs/huginn-setup.md` gain the LocalAI settings, the extra agent, the
   model bake-off procedure, and how to accept or reject from the host.

## 5.5 Excluded scope

- Any viewer change, including accept and reject buttons (slice V2).
- Thread prompts, answers, `escalate`, remote providers, the spend ledger and `ai_policy`
  (later Phase 5 slices). L1 is local only and sends nothing off the network the owner controls.
- Editing or deleting the inbox note. Notes stay where the owner put them.
- Proposing changes to existing tasks, merging duplicates, summarising, or classifying notes into
  threads.
- Model hosting, installing, or tuning LocalAI itself; running more than one model; GPU support.
- Automatic accept of any proposal, under any confidence level.

## 5.6 Dependencies

- H1 deployed and running on the automation host (worker at `/opt/rct`, Huginn agents wired).
- A LocalAI instance reachable over HTTPS from the automation host (it is a separate machine).
  The endpoint **must require an API key** if it is reachable from the internet; an open inference
  endpoint is an invitation to misuse. The key is stored in a mode-600 file, never in Huginn.
- About 10 real inbox-style notes from the owner for the bake-off (no third-party sensitive
  content: they go to a local model only, but they will also be committed nowhere).
- A model chosen from the bake-off, between the two the owner has found, both at Q4:
  - `qwen3.8-27b-jumbo-fusion-q4` (large, slowest).
  - `qwen3-vl-8b-instruct` (about 8B, roughly a third of the size, so expected to be
    several times faster). It is a vision-language model, but the vision part is unused: L1
    sends text only. Use the **Instruct** build, not a Thinking one, so there is no hidden
    reasoning text to pay for.
  - Optional third: a 3B to 4B instruct model, only if both of the above are too slow.

  If the 27B takes more than a few minutes per note, or its answers are no better than the 8B's
  on the same notes, use the 8B. The setting is one env variable, so swapping is a one-line
  change.

## 5.7 Data changes

No database change. Share schema amendments (to be applied in `docs/schema-1.md` with this slice):

1. The worker may create `kind: inbox` job files itself, because there is no viewer action behind
   an inbox note. Their `target` is absent; they carry `source: inbox/<name>` and `source_hash`.
2. A `create` proposal has no `target_id` until applied. On apply the id is allocated and recorded
   as `result_id`. This keeps rejected proposals from consuming ids.
3. A proposal created from a note records `source_note` and `source_hash`. A note whose content
   changes gets a new hash, so it is processed again and older pending proposals from the old
   hash become `superseded`.
4. `status` of a job may be `failed` with a `reason` field and capped `attempts`.

New local files on the automation host: none beyond the existing state folder (the lock file for
`run` goes next to `poll.json`). New env settings are listed in 5.4.2.

## 5.8 Security / authorization rules

- **The model is untrusted output.** It can only fill three fields. The worker constructs and
  validates every file and path, rejects anything outside `tasks/`, and escapes marker sequences.
- **The note is untrusted input** (it may contain instructions aimed at the model, or text pasted
  from elsewhere). The system prompt states that the note is data. Even if the model obeys such
  text, the worst outcome is a wrong proposal in the review list, because the model cannot write
  or call anything.
- **Human gate.** Only `apply` creates a task. There is no auto-accept and no confidence bypass.
- **Writes** are guarded: `If-None-Match: *` for a new task, `If-Match` for any later update. The
  worker is the single writer of jobs, proposals and tasks created through it.
- Credentials: the LocalAI key (if any) and the Nextcloud app password live only in mode-600 files.
  Logs and job files never contain either.
- **Privacy:** the note content is sent to LocalAI only. The job log records the byte count and the
  model name, not a second copy of the note.
- No `{{ }}` interpolation in any Huginn command; the wrapper reads settings from the
  root-owned env file.

## 5.9 Failure conditions

| Condition | Result |
| --- | --- |
| LocalAI unreachable or times out | job `failed` (attempt counted), exit 3; next run retries up to 3 attempts |
| Model returns invalid JSON twice | job `failed`, reason "invalid model output"; no proposal written |
| Model returns 0 tasks | job `done` with a note "no tasks found"; no proposal |
| Note too long | job `failed`, reason "note too long, split it"; no model call |
| Note edited while a job runs | the result is discarded when the hash no longer matches; the new hash is processed next |
| A task with the same title already exists | still proposed; the review list shows it (dedupe is a later slice) |
| `apply` on a stale or already decided proposal | refuses with a clear message, changes nothing |
| `apply` and the task file already exists | proposal `stale`, nothing overwritten |
| Worker killed mid-job | lease expires, job returns to `queued`; the unique idempotency key stops a duplicate proposal |
| A second `run` starts while one is working | prints `busy`, exit 0 |

## 5.10 Test plan

Worker unit tests only; a stub LocalAI server in the style of the existing WebDAV stub. No test
calls a real model.

- Client: request carries model, schema and limits; key read from file; timeout surfaces as a
  share-style error; invalid then valid output retried once; invalid twice fails.
- Validation: titles, tags, dates, task count, marker escaping, path and id never taken from the
  model; extra keys ignored or rejected as defined.
- `extract`: prints candidates and timing; writes nothing.
- `run`: new note creates job and proposals; unchanged note does nothing and calls no model; edited
  note is reprocessed and supersedes; oversized note fails without a model call; three failed
  attempts stop; lease expiry recovers a crashed job; lock gives `busy`; one job per invocation.
- `apply` / `reject`: id allocated at apply and not before; rejected proposals consume no id;
  idempotent repeat; existing file gives `stale`; changed note hash is refused; path stays under
  `tasks/`.
- Loop protection: the files `run` writes (jobs, proposals) never cause `poll` to call the model,
  and `poll` never creates a job.
- Wrapper: `rct-run.sh` mirrors the `rct-poll.sh` env-file safety tests.

Manual (owner, on the real share and LocalAI): the bake-off on ~10 notes; a note produces
proposals visible in the viewer; accept one, reject one; an edited note is re-proposed; stop
LocalAI and check one digest email within the hour.

## 5.11 Rollback / reversal notes

Disable the "RCT run" agent in Huginn; nothing else depends on it. Jobs and proposals are plain
files and can be deleted from Nextcloud (versioning keeps them). Accepted tasks are normal task
files the owner can edit or delete. Reverting the code leaves the share valid for H1 and W1.

## 5.12 Completion criteria

- A note dropped in `inbox/` yields reviewable proposals with no manual server step, and `apply`
  turns one into a valid task that the next poll indexes and the viewer shows.
- The model, its settings, and the measured time per note are recorded from the bake-off.
- An idle interval costs one `PROPFIND` of `inbox/` and `jobs/` and no model call.
- A model failure never loses a note or creates a duplicate proposal.
- All suites pass in CI.
- Findings (real model behaviour, ETag behaviour for notes created in the Nextcloud editor) are
  written to `docs/huginn-setup.md` or the next slice.

## Decisions

1. **Accept path in L1: command on the host.** Buttons wait for V2. (Recommended. The alternative,
   building V2 first, delays the first real use of LocalAI.)
2. **`run` is a separate agent from `poll`.** A slow model call must never delay change detection.
3. **One note, one job, one invocation.** Simple, predictable load for a CPU-only machine.
4. **Local only.** Remote providers and the spend cap arrive with `escalate`, later.

5. **Bake-off between `qwen3.8-27b-jumbo-fusion-q4` and `qwen3-vl-8b-instruct`** (the owner's
   choices), judged on measured seconds per note and answer quality on the same notes, not on
   size. Recommendation: expect the 8B to be the working model and the 27B to be kept only if
   it is clearly better.

### Answered by the owner

- The LocalAI endpoint is reachable from the automation host over public HTTPS, and `qwen3-vl-8b-instruct`
  is installed there. **It currently answers without an API key.** The owner sets a key in LocalAI
  before the worker is deployed; the worker already reads it from `RCT_LLM_KEY_FILE`.

### Open for the owner

- Roughly 10 real notes to use for the bake-off.
