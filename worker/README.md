# Worker (schema validator, reindex, WebDAV, poll, LocalAI, job lanes)

Python reference code for the Nextcloud/Huginn plan (`docs/plan-nextcloud-huginn.md`).
Validates files against `docs/schema-1.md`, reindexes the share, dry-runs task extraction, and
processes job files (`act`, `run`, `apply`, `reject`; contract: `docs/slices/worker-2-job-actions.md`).

```
pip install -r requirements.txt
python -m rct validate ../samples/RCT-test
python -m unittest discover -s tests -t .
```

`samples/RCT-test/` mirrors the layout of the Nextcloud test share.

## Reindex

`python -m rct reindex <share-folder>` writes `index.json` (tasks, threads, jobs, proposals and a
`problems` list) used by the viewer. Output is deterministic. Regenerate the sample index with
`cd worker && python3 -m rct reindex ../samples/RCT-test`.

Local writes use a cross-process directory lock and atomic replacement; the lock coordinates
worker runs, not other editors. Indexes larger than the viewer's 1 MiB limit are rejected without
replacing the existing file.

## Reindex against Nextcloud

`python -m rct reindex --webdav` reads the share over WebDAV and writes only `index.json`. It writes
nothing when the content is unchanged, and uses `If-Match` (or `If-None-Match: *` for a new file), so
a concurrent edit is never overwritten.
If an existing index has no ETag, a changed index cannot be published.

Settings come from the environment:

| Variable | Example |
| --- | --- |
| `RCT_WEBDAV_URL` | `https://next.example.com/nextcloud/remote.php/dav/files/bot-in-space` |
| `RCT_WEBDAV_USER` | `bot-in-space` |
| `RCT_WEBDAV_ROOT` | `BotShare/RCT-test` |
| `RCT_PASSWORD_FILE` | `/etc/rct/password` (app password, `chmod 600`) |

The URL must be `https` (plain `http` is accepted only for localhost). Redirects are not followed.

Exit codes: `0` ok, `1` ok with problems listed in the index, `2` usage or config error,
`3` share unreachable or refused, `4` write conflict (run again).

Then set `SHARE_SOURCE=webdav` (and the matching `SHARE_*` settings) for the viewer.

## Scheduled poll

`python -m rct poll --webdav` is the command a scheduler runs. It lists the share (no file bodies are
fetched), hashes every file's ETag in `tasks`, `threads`, `jobs` and `proposals`, and reindexes only
when that fingerprint differs from the one saved after the last successful run. `index.json` is not
part of the fingerprint, so the worker's own write never starts another run.

Output is one line: `unchanged`, `busy` (another poll holds the lock), or the reindex line. It uses
the same settings and exit codes as `reindex --webdav`, plus `RCT_STATE_FILE` (default
`~/.local/state/rct/poll.json`, mode 600, hashes and a timestamp only). The state is only a cache:
delete it to force one reindex. A failed run does not update it, so the next poll retries.

`bin/rct-poll.sh` is the fixed command line for Huginn or cron. It reads its settings from
`/etc/rct/env` (see `rct.env.example`) rather than from the caller. Setup, the Huginn agents and the
failure digest: `docs/huginn-setup.md`.

## LocalAI dry run (`extract`)

`python -m rct extract --file NOTE.md` sends one local note to LocalAI and prints the task
candidates it finds and how long the model took. It **writes nothing** to the share or anywhere
else, so it is safe for comparing models on real notes. The model may only return a title, an
optional due date and tags per task; the worker validates the reply, escapes `<!-- rct:` markers,
and retries once if the reply is invalid.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RCT_LLM_URL` | required | LocalAI base URL, `https` (plain `http` only for localhost) |
| `RCT_LLM_MODEL` | required | model id as listed by `/v1/models` |
| `RCT_LLM_KEY_FILE` | none | file holding an API key (`chmod 600`); omit while the server is open |
| `RCT_LLM_TIMEOUT` | `1800` | seconds to wait for a reply (a CPU-only 27B model is slow) |
| `RCT_LLM_MAX_TOKENS` | `400` | reply length cap for `extract` |
| `RCT_LLM_ANSWER_TOKENS` | `600` | reply length cap for a thread prompt answer (`run`) |
| `RCT_LLM_MAX_NOTE_BYTES` | `4096` | a longer note is refused, never truncated |
| `RCT_LLM_JSON_MODE` | `on` | set `off` if the backend rejects `response_format` |

Exit codes: `0` ok, `1` note refused or reply invalid twice, `2` config or unreadable file, `3`
LocalAI unreachable, slow or refusing. `bin/rct-extract.sh NOTE.md` runs it with the settings from
`/etc/rct/env`. Setup on the Huginn host and the model comparison: `docs/huginn-setup.md`
section 10.

## Job lanes (`act`, `run`, `apply`, `reject`)

The viewer never writes records. It drops a job file into `jobs/`; the worker does the write
(`docs/slices/worker-2-job-actions.md`, `docs/schema-1.md`). Two lanes, each with its own lock, so a
slow model call never delays a quick owner action. All use the same settings and `--webdav` flag as
`poll`; a lane that changed anything finishes by polling, so the viewer sees the result.

| Command | Wrapper | Does |
| --- | --- | --- |
| `python -m rct act --webdav` | `bin/rct-act.sh` | the fast lane, never calls the model: `apply`, `reject` and `edit` jobs (`set_status`, `append_note`), up to 20 per run |
| `python -m rct run --webdav` | `bin/rct-run.sh` | the model lane, one job per run: a `prompt` job (thread question) first, then an inbox note that is new or changed, which becomes a pending proposal |
| `python -m rct apply p-0007 --webdav` | `bin/rct-decide.sh apply p-0007` | accept a pending proposal (creates the task, or appends the exchange to the thread) |
| `python -m rct reject p-0007 --webdav` | `bin/rct-decide.sh reject p-0007` | reject it (a rejected answer keeps the question and a pointer note) |

Output is `idle`, `busy` (the lane lock is held), or one line per job handled. Exit codes: `0` ok,
`1` a job failed (the reason is in the job file and the viewer), `2` config or usage (a proposal id
must look like `p-0007`), `3` share or model unreachable, `4` write conflict (run again).

Every write uses `If-Match` or `If-None-Match: *`. Job and proposal ids are allocated that way too, so
the viewer and the worker never need a shared lock. Job text and model text are validated and have
`<!-- rct:` escaped before they reach a file; job files are treated as untrusted input. Jobs of kind
`escalate` are left untouched (remote providers are not built yet). Huginn agents and intervals:
`docs/huginn-setup.md`.
