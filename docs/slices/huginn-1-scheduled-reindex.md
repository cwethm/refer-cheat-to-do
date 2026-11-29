# Slice H1: Huginn schedules the worker (change detection and scheduled reindex)

## Status

Built (awaiting merge). Follows `development-slice-protocol.md`. Governed by `docs/plan-nextcloud-huginn.md`
(Phase 4) and `docs/schema-1.md` (proposed). Single user for now. Builds on worker slice W1.

## 5.1 Slice name

Scheduled reindex: a `poll` command in the worker and a Huginn agent pair that runs it (H1).

## 5.2 Objective

Make the viewer follow Nextcloud edits without anyone running the worker by hand. Huginn decides
*when* to run. The worker decides *whether anything changed* and does the work. This keeps the
plan's rule "no business logic inside Huginn", and means the whole behaviour can be unit tested
without Huginn.

## 5.3 User-visible outcome

The owner edits a task in the Nextcloud Text editor and saves. Within one polling interval
(default 5 minutes) the change appears in the viewer, with no command run on the server.
When nothing was edited, the poll does no reads of file content and writes nothing.

## 5.4 Included scope

1. **`python -m rct poll --webdav`** in the worker.
   - Lists the share (the same `PROPFIND` depth 1 listing `reindex` already uses, now also asking
     for `getetag`; no file bodies are fetched) and builds a **fingerprint**: a hash of the sorted
     `(path, server ETag)` pairs for every file in the folders `reindex` reads (`tasks`, `threads`,
     `jobs`, `proposals`), plus any unsafe names it skips. A server that reports no ETag is a share
     error (exit `3`), never a silent "unchanged".
   - Compares it with the fingerprint saved by the last successful run.
   - Different or no saved fingerprint: runs the existing `reindex` code path, then saves the new
     fingerprint. Same: prints `unchanged` and exits without any write.
2. **Loop protection by construction.** `index.json` lives at the share root, outside the folders
   the fingerprint covers, so the worker's own write never triggers another run. Later slices must exclude their own output
   folders the same way (proposals the worker writes, for example); this slice records that rule.
3. **State file.** `RCT_STATE_FILE` (default `~/.local/state/rct/poll.json`), a small JSON file
   holding the fingerprint hash and the time of the last run. Written atomically, mode 600. The
   state is derived: deleting it only causes one extra reindex.
4. **No overlap.** A cross-process lock (the same mechanism the local reindex uses) means a poll
   that starts while another is still running exits `0` with `busy`, so a slow run never stacks up.
5. **Save the fingerprint only after a successful reindex.** A failed or conflicting reindex
   (exit `3` or `4`) leaves the old fingerprint, so the next poll retries.
6. **Exit codes** are those of W1 plus `0` for `unchanged` and `busy`. A log line per run on stdout:
   `unchanged`, `busy`, or the `indexed N record(s), M problem(s)` line `reindex` already prints. No
   passwords, no file content.
7. **Huginn setup**, documented in `worker/README.md` and `docs/huginn-setup.md`:
   - A **Shell Command Agent** on its own 5-minute schedule (no separate Scheduler Agent is
     needed) running one fixed command line that calls the worker's wrapper script. No event data
     is interpolated into the command.
   - A wrapper script `worker/bin/rct-poll.sh` that loads the `RCT_*` variables from
     `/etc/rct/env` (refused unless owned by root or the running user and not writable by others)
     and calls the venv's Python, so the Huginn agent holds no settings or secrets.
     `worker/rct.env.example` documents the file.
   - A **Trigger Agent** that passes on only runs whose exit code is not `0` or `1` (share
     unreachable, authentication failed, write conflict, config error), feeding an **Email Digest
     Agent** scheduled hourly. A failure reaches the owner at most once an hour, however many polls
     failed, and no email is sent in an hour with no failures (confirmed in the smoke test).
8. **Troubleshooting notes** for the known Huginn trap: Shell Command Agents are disabled unless
   Huginn is started with `ENABLE_INSECURE_AGENTS=true`. The setup doc says so and says why it
   is an acceptable risk here (fixed command, no user-supplied input, single-user host).

## 5.5 Excluded scope

- Anything in the viewer. No UI change in this slice.
- Webhooks or push notifications from Nextcloud (polling only; Nextcloud's own change hooks are a
  later option).
- Job files, `process-inbox`, `run-job`, LocalAI, proposals. This slice runs `reindex` only.
- Running more than one share, more than one worker, or the worker on another host.
- Installing or upgrading Huginn itself. It is a dependency (5.6).
- Retry queues and back-off beyond "the next poll tries again".

## 5.6 Dependencies

- Slice W1 (`reindex --webdav`, `Share` abstraction, exit codes) merged and working on the server
  (confirmed by the owner: `indexed 8 record(s), 0 problem(s)`).
- A running Huginn instance on the same host as the worker, with the Shell Command Agent enabled.
  That host is the one running Huginn and Nextcloud (the **automation host**), not the CakePHP app
  server: the worker is copied there (`/opt/rct`) and reaches Nextcloud over `https`.
  If Huginn is not installed yet, the setup doc offers `cron` as a stand-in (one crontab line calling
  the same wrapper script), so the worker code is not blocked by Huginn.
- A Python environment and a mode-600 copy of an app password on the automation host. The app
  server's `~/rct-venv` and `/etc/rct/password` from W1 are not reused.
- The user running Huginn's agents must be able to read the password file and write the state
  file's folder. The setup doc names the one `chown`/`chmod` needed.

## 5.7 Data changes

No database change and no share schema change. One local state file on the server (5.4.3). It is
not stored on Nextcloud and is not part of the repo.

## 5.8 Security / authorization rules

- The poll is read-only against Nextcloud except for the existing guarded `index.json` write.
- The Huginn agent's command line is a single fixed path. It uses no `{{ }}` interpolation of event
  data, so share content or file names can never reach a shell.
- The app password stays in its mode-600 file. The wrapper script reads settings from a root- or
  owner-controlled env file, never from the Huginn agent options (which are stored unencrypted in
  Huginn's database and visible in its UI).
- The state file is mode 600 and holds hashes and a timestamp only.
- Share listing names remain untrusted (W1 rules apply): unsafe names are skipped and reported.
- Failure notifications contain the exit code and a short message, never credentials.

## 5.9 Failure conditions

- Share unreachable or refused: exit `3`, fingerprint not updated, next poll retries.
- `index.json` write conflict (`412`): exit `4`, fingerprint not updated, next poll retries.
- State file missing, unreadable JSON, or wrong version: treated as "no previous fingerprint". One
  extra reindex happens, then a clean state file is written.
- State folder not writable: exit `2` with a clear message, before any network call.
- Two polls overlap: the second exits `0` with `busy`.
- A human edit lands while a reindex runs: the new ETag differs from the saved fingerprint, so the next
  poll reindexes again. Staleness is bounded by one polling interval.
- Huginn stops: the viewer keeps working on the last `index.json`. Nothing is lost.

## 5.10 Test plan

- **Python (unittest), no network, no Huginn.** Reuses the W1 stub WebDAV server:
  - First poll with no state: one reindex, state written, mode 600.
  - Second poll, nothing changed: `unchanged`, zero `GET` and zero `PUT` requests (stub counts).
  - Edit one file in the stub (new ETag): exactly one reindex and one `PUT`.
  - The poll's own `PUT` of `index.json` does not change the next poll's fingerprint (loop test).
  - Reindex conflict (`412`) and share error: exit `4`/`3`, state unchanged, next poll retries.
  - Corrupt, empty or wrong-version state file: one reindex, state rewritten.
  - Lock held by another process: `busy`, exit `0`, no requests made.
  - Fingerprint ignores listing order and `index.json`, counts an edit to any other file, and a
    missing server ETag is a share error.
  - A state folder that cannot be created is exit `2` before any request.
  - The password never appears in output or in the state file.
- The wrapper script has its own unit tests (runs the poll from the env file only; missing,
  group-writable or wrong-Python env is exit `2` with no network call); `shellcheck` is not run in CI.
- No viewer, PHP or browser tests change.
- **Manual smoke test**, once, recorded in the PR: set up the Huginn agents (or the cron stand-in),
  edit a task title in Nextcloud, wait one interval, and see the new title in `/app`. Then confirm the
  Nextcloud file versions of `index.json` show no new version on an idle interval.

## 5.11 Rollback / reversal notes

Disable or delete the two Huginn agents (or the cron line). The viewer keeps showing the last
`index.json`, and `reindex --webdav` still works by hand. Delete the state file to reset change
detection. Revert the PR to remove the `poll` command; W1 is unaffected.

## 5.12 Completion criteria

- An edit made in Nextcloud shows up in the viewer within one polling interval, with no manual step.
- An idle interval makes no write to Nextcloud and fetches no file content.
- The worker's own writes never cause another run.
- A failing run (share down, conflict) reaches the owner in the next hourly digest and recovers by itself on the next
  poll.
- All suites pass in CI.
- Anything learned about Huginn or the real share (agent options, `ENABLE_INSECURE_AGENTS`, ETag
  behaviour for the Nextcloud Text editor) is written to `docs/huginn-setup.md` or the next slice's scope.

## Decisions

1. **Interval:** 5 minutes (confirmed by the owner).
2. **Huginn is installed on the server.** Build with the Huginn agents; the cron stand-in stays
   documented as a fallback only.
3. **Notifications:** throttled hourly email digest of failures (chosen by the owner). Needs working
   SMTP in Huginn; the setup doc covers it.
