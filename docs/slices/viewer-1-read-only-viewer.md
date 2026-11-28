# Slice V1: Read-only viewer over the share

## Status

Proposed. Follows `development-slice-protocol.md`. Governed by `docs/plan-nextcloud-huginn.md`
(Phase 2) and `docs/schema-1.md` (proposed). Single user for now.

## 5.1 Slice name

Read-only viewer over the Nextcloud share (V1).

## 5.2 Objective

Let the owner browse active tasks, research threads, search results and pending proposals on phone
and desktop, reading the share through a server-side proxy. This is the "use the schema" step that
validates schema 1 before it is frozen. Nothing is written in V1.

## 5.3 User-visible outcome

After signing in to `/app`, the owner sees four views:

- **Active tasks:** status `open` or `doing`, sorted by due date then title. Filter by tag and status.
- **Research threads:** status `active` or `parked`. Filter by tag and status.
- **Search:** one box matching title, tags and id across the index.
- **Pending proposals:** proposals with status `pending`, with target, operation and creation time.

Selecting a row opens a detail panel with the rendered Markdown body. Thread detail shows exchanges
(prompt, answers, notes) with the answer status and provider. Proposal detail shows the target and the
proposed content. Links between records (`links`, `thread`) are tappable.

## 5.4 Included scope

1. **Index contract.** `index.json` (derived, worker-owned later) with `schema: 1`, `generated`, and
   arrays `tasks`, `threads`, `proposals`, `jobs`. Each entry carries `id`, `type`, `title`, `status`,
   `tags`, `path`, `etag`, `modified`, plus `due` and `thread` for tasks, `links` for threads, and
   `target_id`, `operation`, `created` for proposals. Unknown fields are ignored.
2. **Minimal local `reindex`.** `python -m rct reindex <folder>` writes `index.json` from a local
   folder by reusing the V0 validator. Only invalid files are listed under `problems`, not indexed.
   Used for the sample share and tests. WebDAV I/O is not part of V1.
3. **Source abstraction in CakePHP.** A `ShareSource` interface with two read-only implementations:
   a local directory (samples and tests) and WebDAV (`PROPFIND`/`GET` with app password).
   Selected by config.
4. **Server-side proxy API** (session-authenticated, read-only):
   `GET /api/share/index`, `GET /api/share/records/{id}`. Responses use the existing
   `data`/`meta`/`error` envelope.
5. **Trimmed client.** The `/app` shell shows only the four views above. Existing views for todos,
   projects, libraries, notebooks, cross-context requests, reference and cheat sheets are removed from
   navigation (code deleted in V2 cleanup, see 5.5).
6. **Markdown rendering.** Rendered client-side by a small sanitising renderer with no raw HTML
   passthrough; `rct:` marker comments are parsed by the client into exchange blocks, never emitted as HTML.
7. **Config.** `share.source` (`local` | `webdav`), `share.local_path`, `share.webdav_base_url`,
   `share.webdav_user`, `share.webdav_root`, `share.password_file` (read at request time; never
   logged, never sent to the browser).

## 5.5 Excluded scope

- Any write: mark done, append note, add prompt, accept or reject a proposal (V2).
- Job creation, LocalAI, Huginn, spend ledger, remote providers.
- Worker WebDAV I/O and the full `reindex` (Phase 3).
- Offline reading and browser storage (needs its own ADR; `client-security.test.mjs` stays as is).
- Deleting the retired domain code, tables and routes. Hiding them from navigation and making the
  share views the landing page is also deferred to that cleanup slice, because the legacy browser tests
  still drive those views. V1 adds the share views alongside them. Removal is a separate slice so this
  one stays reviewable.
- Multi-user sharing, capability model, roles.

## 5.6 Dependencies

- `worker/rct/schema.py` and `samples/RCT-test/` (merged).
- Existing session auth, `/app` shell, e2e harness and CI.
- A Nextcloud bot account and app password for the WebDAV smoke test (already created; optional for CI).

## 5.7 Data changes

None to the database. New files: `index.json` generated into the sample share (committed as a fixture)
and config keys. The old tables are untouched.

## 5.8 Security / authorization rules

- All `/api/share/*` routes require the existing session; anonymous requests get 401.
- The Nextcloud password lives only in the server-side `password_file` (mode 600), outside the repo.
- Record ids are validated against `^(t|th|j|p)-\d{4,}$`; paths are resolved from the index by id and must
  normalise under `tasks/`, `threads/`, `proposals/`, `inbox/`. No client-supplied path is ever fetched.
- Index and file sizes are capped; oversized responses fail with an error, not a truncated render.
- Body text is inserted through `textContent` or the sanitising renderer only. No `innerHTML` with
  share content. `client-security.test.mjs` must keep passing.
- Share content is untrusted: a record cannot change the viewer's behaviour or request other records.
- Jobs and proposals inherit their thread's privacy; they appear only to the signed-in owner.

## 5.9 Failure conditions

- Share unreachable or bad credentials: view shows "Share unavailable" with a retry; no stack trace,
  no URL or credentials in the message.
- `index.json` missing or `schema` unsupported: view shows "Index not ready"; no partial lists.
- Record id absent from the index: 404. File changed since indexing (ETag differs): detail still
  shown with a "may be out of date" notice.
- Malformed record: listed under problems, not rendered as a record.
- Stale response: a monotonic request token in client state prevents an older response from
  repainting a newer list.

## 5.10 Test plan

- **Python (unittest):** `reindex` on the samples produces the expected index; invalid files land in
  `problems`; running it twice is byte-identical.
- **PHPUnit:** `ShareSource` local implementation; `/api/share/*` returns 401 without a session,
  rejects malformed ids, never resolves a path outside the allowed folders, and returns the envelope.
  WebDAV source tested against a stubbed HTTP client (207 listing, 401, timeout).
- **tests/js:** pure functions for filtering, sorting, search and exchange parsing (including the
  one-line reflow form seen from the Nextcloud Text editor, parsed only if the tolerant parser is added).
- **tests/e2e:** four views render from the sample share on a phone-sized and a desktop viewport;
  filters, search and detail panels work; no horizontal scroll at 375px; share content containing
  `<script>` and marker-like text is rendered inert.
- Manual smoke test against the real WebDAV share, once, recorded in the PR.

## 5.11 Rollback / reversal notes

No schema or data change. Revert the PR; the retired views remain in the code and can be re-linked.
The share is never written, so there is nothing to undo there.

## 5.12 Completion criteria

- The four views work over `samples/RCT-test/` through the local source and over the real share
  through WebDAV.
- All existing and new test suites pass in CI, including `client-security.test.mjs`.
- Phone-first layout confirmed at 375px.
- Findings from using the viewer on the samples are written back into `docs/schema-1.md`, and the
  doc is then marked **frozen** or amended.
