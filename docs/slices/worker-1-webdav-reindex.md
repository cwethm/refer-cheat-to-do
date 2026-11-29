# Slice W1: Worker reads and writes the Nextcloud share (reindex over WebDAV)

## Status

Proposed. Follows `development-slice-protocol.md`. Governed by `docs/plan-nextcloud-huginn.md`
(Phase 3) and `docs/schema-1.md` (proposed). Single user for now. Builds on viewer slice V1.

## 5.1 Slice name

Worker WebDAV I/O and `reindex` against the real share (W1).

## 5.2 Objective

Make the viewer show real Nextcloud data. The worker reads the share over WebDAV, validates it,
and writes `index.json` back with an ETag guard, so a scheduler (Huginn, later) can run one command.
This is the first slice where the worker touches the network. It writes exactly one file, `index.json`.

## 5.3 User-visible outcome

After running `python -m rct reindex --webdav` on the server, the V1 views in `/app` show the owner's
real tasks and threads when `SHARE_SOURCE=webdav`. Running the command twice with no file changes
changes nothing on Nextcloud (no new file version, no new ETag).

## 5.4 Included scope

1. **`Share` abstraction** in `worker/rct/share.py` with `list(folder)`, `read(path)` returning
   text and server ETag, and `write(path, text, if_match=None, if_none_match=False)`.
   Two implementations: `LocalShare` (a folder; used by tests and the samples) and `WebDavShare`.
2. **`WebDavShare`** using only the standard library (`urllib`): `PROPFIND` depth 1 per folder,
   `GET`, conditional `PUT`. Basic auth with the app password. 10 s timeout, no redirects, response
   size cap of 1 MiB per file, 5 MiB for listings.
3. **Config** from environment: `RCT_WEBDAV_URL`, `RCT_WEBDAV_USER`, `RCT_WEBDAV_ROOT`,
   `RCT_PASSWORD_FILE`. The password is read from the file at run time. The command refuses a
   password file readable by group or others.
4. **`reindex` over a `Share`.** Reuses the V1 validator and index builder through the abstraction, so
   local and WebDAV runs produce identical output for identical content. The existing
   `python -m rct reindex <folder>` form keeps working unchanged. New form: `reindex --webdav`.
5. **Guarded write.** `index.json` is written only when its content differs from what is stored.
   The `PUT` uses `If-Match` with the ETag read at the start of the run, or `If-None-Match: *`
   when the file does not exist yet. A `412` ends the run as "share changed during the run, try
   again", never a forced overwrite.
6. **Exit codes.** `0` success, `1` success with `problems` in the index, `2` usage or config error,
   `3` share unreachable or authentication failed, `4` write conflict (`412`).
7. **Docs.** Worker README: setup of the bot account, password file, and a cron/Huginn example line.

## 5.5 Excluded scope

- Writing any file other than `index.json`: proposals, jobs, accepted answers (later slices).
- `process-inbox`, `run-job`, `apply-proposal`, LocalAI, Huginn wiring, change detection.
- Deleting or moving files. The worker has no `DELETE`, `MOVE` or `MKCOL` code path in this slice.
- Retry loops and queues. A failed run is simply run again by the scheduler.
- Multi-user shares.

## 5.6 Dependencies

- Slice V1 (`reindex`, index format, viewer proxy) and `worker/rct/schema.py`.
- The Nextcloud bot account `bot-in-space` with write access to `BotShare/RCT-test/` and an app
  password stored server-side (mode 600), outside the repo.

## 5.7 Data changes

No database change. One generated file on the share: `index.json` at the share root. No schema
change; `docs/schema-1.md` is unchanged unless the real share reveals a gap (recorded in 5.12).

## 5.8 Security / authorization rules

- The app password is never logged, never put on a command line, never in an exception message,
  and never written to the share. Error text names the host and status code only.
- The password file must be mode 600 or the command exits `2`.
- Only paths produced by the worker (`index.json`) are written. Names read from a `PROPFIND`
  listing are treated as untrusted: entries containing `..`, a leading `/`, or a backslash are
  skipped and reported under `problems`.
- HTTPS is required for `RCT_WEBDAV_URL`; `http://` is rejected unless the host is `localhost`.
- Redirects are not followed, so credentials cannot be sent to another host.
- Share content is untrusted data. The worker parses it with the existing validator and never
  executes or interpolates it into commands.
- The bot account stays limited to the shared folder (plan, Write safety 1).

## 5.9 Failure conditions

- Unreachable host, TLS error, timeout, or `401`/`403`: exit `3`, one-line message, no partial write.
- `207` listing malformed or over the cap: exit `3`, nothing written.
- A file that is missing between listing and read: skipped and reported under `problems`.
- `PUT` returns `412`: exit `4`, nothing overwritten.
- The share was edited by a human during the run: the next run picks the change up. The index is
  derived data, so a briefly stale index is acceptable and shown as "may be out of date" by the viewer.
- Disk or permission error reading the password file: exit `2`.

## 5.10 Test plan

- **Python (unittest), no network:** `LocalShare` and `WebDavShare` run the same shared test suite.
  `WebDavShare` is tested against a local stub HTTP server started in the test: `PROPFIND` listing,
  `GET`, `PUT` with `If-Match`, `412`, `401`, redirect not followed, oversize body rejected,
  unsafe listing names skipped, password never appearing in raised messages or output.
- `reindex` over a `LocalShare` of the samples is byte-identical to the committed
  `samples/RCT-test/index.json`.
- Unchanged content produces no `PUT` (stub counts requests). Changed content produces exactly one.
- Config tests: missing variable, `http://` remote host, group-readable password file.
- CI runs these with the existing Python step. No CI secrets are needed.
- **Manual smoke test**, once, recorded in the PR: run `reindex --webdav` against the real share,
  confirm `index.json` appears, then open the viewer with `SHARE_SOURCE=webdav`.

## 5.11 Rollback / reversal notes

No database change. Delete `index.json` from the share to return to the previous state; the viewer
then shows "Index not ready". Revert the PR to remove the code. Nextcloud file versioning keeps
earlier copies of `index.json`.

## 5.12 Completion criteria

- `reindex --webdav` produces the same index from the real share that `reindex <folder>` produces
  from an identical local copy.
- The viewer shows the real share's tasks and threads.
- A second run with no changes performs no write.
- All suites pass in CI.
- Anything the real share teaches about schema 1 (for example the Nextcloud Text editor reflowing
  exchange markers) is written back to `docs/schema-1.md` or to the next slice's scope.
