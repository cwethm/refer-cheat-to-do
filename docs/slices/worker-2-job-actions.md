# Slice W2: Job-driven actions and thread prompts (worker)

## Status

Proposed. Follows `development-slice-protocol.md`. Governed by `docs/plan-nextcloud-huginn.md`
(Phases 4 and 5, "Viewer-to-worker interface: Nextcloud is the queue") and `docs/schema-1.md`
(amendments marked "W2"). Builds on W1, H1 and L1 (`run` and `apply` / `reject` as defined there).
The viewer half is V2 (`docs/slices/viewer-2-write-actions.md`); the two meet only at the job file
format below. Single user for now.

## 5.1 Slice name

Worker side of every owner action that is not a command on the host: accept or reject a proposal,
mark a task done, append a note, ask a thread a question (W2).

## 5.2 Objective

The plan says the viewer never calls the worker and never writes records: it drops a **job file**
into `jobs/`, and the worker does the write. W1 and H1 made the worker read; L1 makes it propose.
W2 makes it act on the owner's decisions, and answer a thread prompt with LocalAI, so the viewer
can offer every MVP action without a second interface or a network service.

## 5.3 User-visible outcome

1. The owner taps **Accept** on a proposal in the viewer. Within about two minutes the task exists
   and the proposal shows as accepted.
2. The owner taps **Mark done** on a task, or adds a note. Within about two minutes the file has
   changed (status line or an appended note) and the list shows it.
3. The owner types a question on a thread. The job runs when the model is free; the answer arrives
   as a pending proposal. Accepting it appends the question and answer to the thread. Rejecting it
   keeps the question and leaves a pointer note, as `docs/schema-1.md` requires.
4. A job that cannot be done (stale, too long, model down) shows as failed with a short reason in
   the viewer's queue list; nothing is lost and nothing is half written.

## 5.4 Included scope

1. **`python -m rct act --webdav`** (the *fast lane*; never calls the model).
   - Lock: its own lock file next to the poll state (`act.lock`). A second `act` prints `busy`, exit 0.
   - Lists `jobs/`, and for every `queued` job of kind `apply`, `reject` or `edit` (oldest first,
     at most 20 per run): marks it `running` with a 5 minute lease, does the action, marks it `done`
     or `failed` with `reason`. A `running` job whose lease expired is claimed again and counts an
     attempt; a job that has used its 3 attempts becomes `failed` (`gave up after 3 attempts`).
   - Finishes by running the poll logic (fingerprint, reindex if changed) so the viewer sees the
     result without waiting for the next poll. `busy` from the poll lock is not an error.
   - Exit codes as for `poll`: 0 ok/idle/busy, 1 ok but a job failed (the owner can see why), 2 config,
     3 share error, 4 write conflict on a job file.
2. **Job kinds** (schema amendment W2):
   - `apply` / `reject`: `target` is a proposal id. Same logic as the L1 commands.
   - `edit`, `action: set_status`: `target` is a task or thread id, `from` and `to` are statuses valid
     for that type. Applied only if the file's current status equals `from` (else job `failed`,
     reason `stale`). Only the `status:` line and the `modified:` line change; no other byte of the
     file is touched.
   - `edit`, `action: append_note`: the note text is the job body (max 2,000 characters). It is appended
     to the end of the file as a new paragraph `> note YYYY-MM-DD: text` (single blockquote, no HTML, no
     markers; a text containing `<!-- rct:` has the sequence escaped). Allowed on tasks and on threads.
     The file's `modified:` line is updated, as it is for `set_status` and for every append that
     accepting a proposal makes to a thread.
   - `prompt`: `target` is a thread id, `prompt` is its `q-` id, the prompt text is the job body (max
     4,000 characters). Handled by `run` (model lane), see 3.
3. **`run` handles `prompt` jobs** (L1 defined `run` for inbox notes). Order per invocation: a queued
   `prompt` job first (the owner is waiting), otherwise an inbox note. One model call per invocation.
   - Context sent: the thread title and tags, the last three *accepted* exchanges (prompt and answer),
     capped at 4 KiB, then the prompt. The system prompt states that the thread text and prompt are
     data. Hidden reasoning (`<think>...</think>`) is stripped. Settings: `RCT_LLM_ANSWER_TOKENS`
     (default 600). Answer capped at 8 KiB; empty answer fails the job (`reason: empty answer`).
   - Result: one `append` proposal, `source_job` the job, body `## Proposed content` holding the exchange
     fragment (prompt, answer with `by=localai model=<name> status=accepted`, `rct:end`) and `## Diff`.
     The job becomes `done`. No write to the thread happens now.
   - Accepting the proposal re-reads the thread, **appends the fragment to the current text**, validates
     the whole result, and writes with `If-Match` on that read. Because it appends to the current file
     and never replaces it, a concurrent human edit is never lost (the write simply retries on 412 once,
     then marks the job failed `conflict`). Idempotent by answer id: if `a-NNNN` is already in the thread
     the proposal is marked accepted without a second write.
   - Rejecting appends the prompt plus `<!-- rct:note prompt=q-... proposal=p-... status=rejected -->` and
     `rct:end`, with the same idempotency rule, then marks the proposal `rejected`.
4. **Allocation and atomic create.** Job and proposal files are named by id only (`jobs/j-0310.md`,
   `proposals/p-0051.md`, amendment W2). An id is chosen as highest existing + 1 and written with
   `If-None-Match: *`; a 412 means someone else took it, so the next id is tried (at most 5 times).
   This makes the viewer and the worker safe writers into the same folder with no shared lock.
   Task ids (L1) are allocated the same way and under the `act`/CLI lock.
5. **Index.** `index.json` job entries gain `kind`, `target`, `attempts`, `created`, `updated`,
   `reason`, `action` and `result_id`. `queued` and `running` jobs are always listed; `done` and
   `failed` jobs only while `updated` is within the last 14 days, so the index does not grow forever
   (the files stay). Proposal entries gain `source_job`, `decided_at`, `result_id`.
6. **Huginn.** Two wrappers and agents: `rct-act.sh` every **1 minute**, `rct-run.sh` every **5 minutes**
   (L1). Both feed the existing failure trigger and hourly digest (exit codes 2, 3, 4 only).
7. **Docs.** `worker/README.md`, `docs/huginn-setup.md` (agents, interval reasoning, what a failed job
   looks like), `docs/schema-1.md` amendments.

## 5.5 Excluded scope

- Remote providers, `escalate` jobs, `ai_policy` enforcement beyond `local`, the spend ledger. The
  validator keeps accepting `escalate` jobs in files, but `act` and `run` leave them queued and the
  viewer never creates them. A later slice adds them.
- Editing any front-matter field other than `status`; reordering, deleting or renaming files.
- Automatic accept of anything. Every apply is an owner action.
- Creating tasks or threads directly from the viewer (the inbox path covers capture).
- Cancelling a queued job from the viewer.

## 5.6 Dependencies

- L1 (LLM client, `extract` validator, `run` for inbox notes, apply/reject logic).
- Folders `jobs/`, `proposals/`, `tasks/`, `threads/`, `inbox/` exist on the share (the worker has no
  create-folder code; the setup guide says so).

## 5.7 Data changes

Schema amendments (documented in `docs/schema-1.md` with this slice):
file names by id for jobs and proposals; job kinds `reject` and `edit`; job fields `action`, `from`,
`to`, `reason`, `source`, `source_hash`; `cost` optional for local kinds; proposal fields `source_note`,
`source_hash`, `answer`, `decided_at`, `result_id`, `result_path`, `result_hash`; proposal `create` has
no `target_id` until applied. No data migration: the existing sample files stay valid.

## 5.8 Security / authorization rules

- **Job files are untrusted input.** The viewer is a web app; treat its output as if an attacker wrote
  it. The worker validates every job field against fixed vocabularies and caps before acting, resolves
  paths from ids only (never from a job field), and writes only under `tasks/`, `threads/`,
  `proposals/`, `jobs/`, never from a job-supplied path.
- A job can only: apply or reject an existing pending proposal, change one status line to a value valid
  for the record type (when it equals `from`), append one escaped quoted note, or queue one prompt.
- Text from jobs and models is escaped for `<!-- rct:` before it reaches any file.
- Writes are `If-Match` / `If-None-Match`. Nothing is forced; no delete, move or folder creation.
- Credentials live in mode-600 files; job files, proposals and logs never contain a key or password.
- The model sees only the thread title, tags, up to three accepted exchanges and the prompt; nothing
  leaves the owner's LocalAI machine.

## 5.9 Failure conditions

| Condition | Result |
| --- | --- |
| Job malformed (unknown kind, bad id, over a cap) | job `failed`, `reason: invalid job`; nothing else happens |
| Target missing | `failed`, `reason: target not found` |
| `set_status` and current status differs from `from` | `failed`, `reason: stale` |
| Proposal not `pending` | `apply`: `done` with `reason: already <status>` if it is `accepted` (idempotent), else `failed` |
| Write refused with 412 twice | `failed`, `reason: conflict`; the file is untouched |
| Model unreachable / invalid | job `failed` with attempts counted, retried up to 3; exit 3 from `run` |
| Worker killed mid-job | lease expiry requeues; apply and append are idempotent by id |
| Two `act` runs at once | the second prints `busy`, exit 0 |
| Job file edited by hand to look valid | it is validated like any other; a forged job can do only what 5.8 lists |

## 5.10 Test plan

Worker unit tests (`unittest`, stub servers, local share) and sandbox end-to-end scenarios (S1).

- Id allocation: concurrent creates never share an id (412 retry); folder listing with gaps.
- `act`: each kind happy path; `set_status` stale; note escaping; unknown kind and oversize rejected
  without touching targets; lease expiry; max attempts; 20-job cap; `busy`; only `status` and
  `modified` lines change (byte-compare the rest); poll runs afterwards and index updates.
- `apply` / `reject` for `create`, `append`; idempotent repeat; crash between steps (simulated by a
  write failure) retried to a single task or single exchange.
- `run` prompt path: context assembly and caps; reasoning stripped; proposal body; thread untouched
  until accepted; accept appends to a thread edited meanwhile without losing the edit; reject leaves a
  pointer.
- Loop protection: jobs written by `act` or `run` do not make `poll` call a model or create a job.
- Sandbox: the same flows through real Nextcloud (ETags, `If-None-Match`) with a stub LocalAI.

Manual (owner): tap each action in the viewer on the real share and watch it land; stop LocalAI and
see one failed prompt with a reason and one digest email.

## 5.11 Rollback / reversal notes

Disable the "RCT act" and "RCT run" agents; jobs stay queued and harmless. Job and proposal files are
plain files and can be deleted from Nextcloud (versioning keeps them). Changed tasks and threads are
ordinary files with Nextcloud version history. Reverting the code leaves the share valid for W1/H1/L1.

## 5.12 Completion criteria

- Each action in 5.3 works end to end in the sandbox and, after deploy, on the real share.
- A second writer (viewer) and the worker can create jobs and proposals at the same time without an id
  collision (tested).
- A failure always leaves the file and the job in a state the owner can read.
- Suites pass in CI. `docs/huginn-setup.md` lists the new agents and their intervals.

## Decisions

1. **Two lanes, one share.** `act` (fast, no model, 1 minute) and `run` (model, 5 minutes) never block
   each other; a slow model call cannot delay "mark done". (Recommended.)
2. **The owner's tap is the decision.** Mark done and notes are not proposals waiting for a second
   approval; the job file is the audit record and the write is ETag-guarded. This is a small change from the
   plan's "both use the proposal path": the ETag guard and audit remain; the redundant second tap goes.
3. **Appends never replace a file.** Answers and notes are added to the current text, so a concurrent
   human edit cannot be lost. (Recommended.)
4. **Names by id.** Makes `If-None-Match: *` a real uniqueness check across two writers. (Recommended.)
