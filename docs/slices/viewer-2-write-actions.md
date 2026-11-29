# Slice V2: Viewer write actions (jobs)

## Status

Proposed. Follows `development-slice-protocol.md`. Governed by `docs/plan-nextcloud-huginn.md`
("Viewer-to-worker interface: Nextcloud is the queue") and `docs/schema-1.md` (amendments marked
"W2"). Builds on V1. The worker half is W2 (`docs/slices/worker-2-job-actions.md`); the two meet only
at the job file format below. Single user for now.

## 5.1 Slice name

Viewer actions that create job files: accept or reject a proposal, mark a task done, add a note, ask
a thread a question, and see the queue (V2).

## 5.2 Objective

V1 shows the share; V2 lets the owner act on it from a phone, without ever letting the browser or the
PHP app write a record. The viewer's only write is a new file in `jobs/`. The worker does the rest.

## 5.3 User-visible outcome

On `/app`, signed in:

- **Pending proposals:** each detail shows the proposed content with **Accept** and **Reject**.
  After a tap the proposal shows "Accept requested" (job id) until the worker has applied it.
- **Task detail:** **Mark done** (or **Reopen** on a done or dropped task) and **Add a note**.
- **Thread detail:** **Add a note** and **Ask local AI** (a text box; the answer returns later as a
  pending proposal).
- **Queue** (new view): jobs that are queued, running, failed, or finished in the last 14 days, with
  kind, target, status and the failure reason. Failed jobs are obvious. It refreshes itself while open.

Every action says plainly that it is queued, not done, and roughly how long it takes (about two
minutes for actions, longer for a model answer).

## 5.4 Included scope

1. **`POST /api/share/jobs`** (session-authenticated, CSRF protected like the other API writes).
   JSON body, one of:
   - `{"kind":"apply","target":"p-0051"}` and `{"kind":"reject","target":"p-0051"}`
   - `{"kind":"edit","target":"t-0042","action":"set_status","from":"open","to":"done"}`
   - `{"kind":"edit","target":"t-0042","action":"append_note","text":"..."}` (task or thread)
   - `{"kind":"prompt","target":"th-0007","text":"..."}`
   Response `201` with the envelope `{"data":{"id":"j-0310","kind":"...","status":"queued"}}`.
2. **Server-side validation** (nothing the browser sends is trusted): `kind` from the fixed list;
   `target` must match the id pattern *for that kind* (`p-` for apply/reject, `t-` or `th-` for edit,
   `th-` for prompt) and must exist in the current index (404 otherwise); a proposal must be `pending`
   in the index (409 otherwise); `from` and `to` must be statuses valid for the target's type and
   different from each other; `text` is required for notes and prompts, trimmed, at most 2,000 characters
   (notes) or 4,000 (prompts), NUL and control characters other than newline and tab removed, newlines
   normalised; any other field is a 400. Over-limit and malformed requests change nothing.
3. **Writing the job.** A `ShareSink` beside `ShareSource`, with a local-folder implementation (tests,
   samples) and a WebDAV one (`PUT`, `If-None-Match: *`, `PROPFIND` of `jobs/` to find the next id).
   File: `jobs/j-NNNN.md`, name by id only. The id is the highest existing `j-` id + 1; a `412` or an
   "already exists" means another writer took it, so the next id is tried, at most 5 times, then `503`.
   Front matter fixed by the server, never containing user text:

   ```yaml
   schema: 1
   type: job
   id: j-0310
   kind: edit            # apply | reject | edit | prompt
   target: t-0042
   action: set_status    # edit only: set_status | append_note
   from: open            # set_status only
   to: done              # set_status only
   prompt: q-0310        # prompt only; same number as the job id
   status: queued
   created: 2026-11-29T12:00:00Z
   updated: 2026-11-29T12:00:00Z
   lease_until: null
   attempts: 0
   by: owner
   ```

   For `append_note` and `prompt` the text is the **file body** (after the closing `---`), not YAML.
4. **Rate limit.** At most 60 job creations per hour per user (the existing `RateLimiter`), then `429`.
5. **Client.** Buttons and forms as in 5.3, a Queue view, and pure functions for building requests,
   validating text length, labelling job state and finding the job that concerns a record. Text
   from the share and from the API is inserted with `textContent` only. No data is stored in the
   browser (`client-security.test.mjs` stays as is). A button disables while its request is in flight
   so a double tap makes one job.
6. **Index use.** The client reads job entries (`kind`, `target`, `action`, `status`, `reason`, `created`,
   `updated`) from `index.json`, which W2 extends. Until the worker reindexes, the client may show the
   new job as "just queued" from the `201` response; it must not invent a result.
7. **Config and docs.** The viewer needs *write* access to `jobs/` on the share: the setup guide tells
   the owner the bot account must be able to edit the shared folder. `docs/huginn-setup.md` and
   the viewer section of the README describe the new actions and the queue.

## 5.5 Excluded scope

- Any write other than a new file in `jobs/`. The viewer never writes a task, thread, proposal or
  index, and never calls the worker.
- Cancelling or editing a queued job, retries from the viewer (a failed job is re-created by tapping
  again), push notifications, offline support.
- `escalate` jobs, remote providers, `ai_policy` editing (a later slice).
- Creating tasks or threads directly (capture is the inbox).
- Deleting the retired CakePHP domain code (the cleanup slice).

## 5.6 Dependencies

- V1 (`ShareService`, `ShareController`, the `/app` client and its tests).
- The job file format above and the amendments in `docs/schema-1.md`. W2 implements the worker side;
  V2 is tested without it by checking the files it writes (and, in the sandbox, with it).

## 5.7 Data changes

No database change. New files appear in `jobs/` on the share; nothing else is written.

## 5.8 Security / authorization rules

- Session required; anonymous gets 401. State-changing request: the same CSRF protection the other API
  writes use. Rate limited (5.4.4).
- The server, not the browser, decides every byte of front matter. User text appears only in the body.
- Targets are checked against the index; no path is ever taken from the request. File names are built from
  the allocated id only.
- Job bodies and the share are untrusted when read back: rendered by `textContent` or the sanitising
  renderer only.
- The share password stays in the server-side `password_file`; it never reaches the browser or logs.
  Error messages carry no URL, host or credential.
- A forged or replayed request can at worst queue an action the owner could have queued; the worker's
  own checks (W2 5.8) still apply, so an invalid job fails harmlessly.

## 5.9 Failure conditions

| Condition | Result |
| --- | --- |
| Not signed in | 401 |
| Malformed body, unknown field, bad enumeration, text empty or too long | 400 with a message that names the field; nothing written |
| Target not in the index | 404 |
| Proposal no longer pending in the index | 409 |
| Rate limit | 429 |
| Share unreachable or write refused | 503 "Share unavailable"; client shows a retry, no job is assumed |
| Id still contended after 5 tries | 503 |
| Request succeeds but the worker is down | the job stays `queued`; the Queue view shows it aging, so a stuck worker is visible |

## 5.10 Test plan

- **PHPUnit:** `POST /api/share/jobs` 401 without a session; each valid body writes exactly one file with
  the expected front matter and body; every invalid case in 5.9 writes nothing; id allocation skips an
  existing id and survives a simulated collision; user text never appears in front matter (including
  text that contains `---` and YAML); rate limit; WebDAV sink against a stubbed HTTP client (201, 412
  then 201, 401, timeout). Local sink and the worker's `validate` agree: a written job passes
  `python -m rct validate`.
- **tests/js:** request builders, text validation, job state labels and record-to-job lookup;
  `client-security.test.mjs` still passes.
- **tests/e2e:** on a phone-sized and a desktop viewport, against a temporary copy of the sample share:
  accept and reject a proposal, mark done, add a note, ask a thread; each makes one job file and shows
  its "queued" state; the Queue lists them; a double tap makes one job; script text in a note renders
  inert; no horizontal scroll at 375px.
- Manual: once on the real share, each action, recorded in the PR.

## 5.11 Rollback / reversal notes

Revert the PR. Jobs already written stay in `jobs/` and are handled or ignored by the worker; delete
them from Nextcloud if unwanted. Nothing else was written.

## 5.12 Completion criteria

- Every action in 5.3 creates a valid job file that `python -m rct validate` accepts and, with W2, is
  carried out end to end (sandbox).
- All suites pass in CI, including `client-security.test.mjs`, at desktop and 375px widths.
- The owner can tell, from the viewer alone, whether an action is queued, done or failed and why.

## Decisions

1. **Viewer writes only job files.** (Plan decision; kept.)
2. **One endpoint, strict vocabularies**, rather than one endpoint per action, so validation lives in
   one place and the file format stays small. (Recommended.)
3. **User text in the file body, never in YAML**, so no escaping mistake can alter a job's meaning.
   (Recommended.)
4. **Queue as its own view**, so a stuck or failing worker is visible without opening a record.
   (Recommended.)
