# Worker (schema validator, reindex, WebDAV, poll)

Python reference code for the Nextcloud/Huginn plan (`docs/plan-nextcloud-huginn.md`).
Currently only validates files against `docs/schema-1.md`.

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
