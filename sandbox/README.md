# Sandbox: end-to-end stack (slice S1)

A throwaway Docker stack for the Nextcloud + Huginn + worker plan: a real Nextcloud 35, a real
Huginn, a stub that speaks LocalAI's chat API, and a mail catcher. `./run.sh` starts it, seeds a
share from `samples/RCT-test`, runs the scenarios and prints a pass/fail list. Contract:
`docs/slices/sandbox-1-docker-e2e.md`.

Everything here is a throwaway. Every port binds to `127.0.0.1`, every credential is a fixed value
that protects nothing, and no real hostname or key appears in these files. Never expose the stack.

## Requirements

Docker Engine with Compose v2 (`docker compose version`), your user in the `docker` group, and about
8 GB of free disk for the images. No other tools: `e2e.py` is Python standard library only.

If `docker info` says permission denied right after you were added to the group, start a new login
shell, or run the commands as `sg docker -c './run.sh'`.

## Commands

```
./run.sh                 clean start, set up, run every scenario, leave the stack running
./run.sh --keep          same, but reuse the containers and volumes from the last run
./run.sh test [NAME ...] run all scenarios, or only the named ones, against the running stack
./run.sh down            remove the containers, volumes and the built image
./run.sh logs [SERVICE]  show a service's log (nextcloud, db, huginn-web, huginn-threaded, llm, mailpit)
python3 e2e.py list      print the scenario names
```

Exit codes: `0` every scenario passed, `1` a scenario or a service failed, `2` Docker, an image or
a port is not usable. The first run pulls several GB and builds the Huginn image; later runs reuse
them. The pulled images are pinned by digest in `compose.yml`.

## What is in the stack

| Service | What it is | Reachable at |
| --- | --- | --- |
| `nextcloud` | Official image, Nextcloud 35.0.3, SQLite, user `bot-in-space` | http://127.0.0.1:18080 |
| `huginn-web`, `huginn-threaded` | Official Huginn image (Ubuntu 24.04, Python 3.12) plus the worker | http://127.0.0.1:13000 |
| `db` | MySQL 8.4 for Huginn | internal only |
| `llm` | `llm/server.py`: a LocalAI stand-in that serves replies a test scripts in advance | http://127.0.0.1:18089 |
| `mailpit` | SMTP catcher; the Email Digest agent's mail lands here and goes nowhere else | http://127.0.0.1:18025 |

Change a port with `SANDBOX_NEXTCLOUD_PORT`, `SANDBOX_HUGINN_PORT`, `SANDBOX_LLM_PORT` or
`SANDBOX_MAIL_PORT`. Throwaway logins: Nextcloud admin `admin` / `sandbox-admin-password`; the bot
`bot-in-space` / `BotPass-sandbox-1` (the worker uses an app token for it, not this password);
Huginn `admin` / `sandbox-huginn-password`.

The Huginn containers and the stub share the Nextcloud container's network namespace. The worker
therefore reaches Nextcloud at `http://localhost/...` and the stub at `http://localhost:8089`, which
is the one place it allows plain `http`. No worker code is relaxed for the sandbox. The worker
itself is bind-mounted read-only from `../worker`, so the sandbox always runs the code in your
working tree, and the laid-out paths match the host: `/opt/rct/worker`, `/opt/rct/venv`,
`/etc/rct/env`, `/var/lib/rct`.

## Scenarios

Each runs on its own from a known state and passes or fails independently. Run one with
`./run.sh test NAME`.

| Scenario | What it proves |
| --- | --- |
| `nextcloud-contract` | PROPFIND returns ETags; a PUT changes them; a stale `If-Match` gives 412; a correct one gives 204; `If-None-Match: *` on an existing file gives 412 |
| `poll-cycle` | the first poll indexes the seed, the second says `unchanged` and sends only PROPFIND, an edit is picked up by the next poll |
| `wrong-password` | a wrong password makes the poll exit 3 with a 401 message and leaves the share untouched |
| `write-conflict` | a person editing a job file between the worker's read and write makes the worker exit 4; their edit survives and a rerun works |
| `act-jobs` | a status edit touches only `status` and `modified`; notes are escaped; bad jobs fail visibly |
| `prompt-and-answer` | a thread question becomes a model answer proposal; accepting it (after a human edit) and rejecting it both work |
| `extract-good`, `extract-fenced-and-empty`, `extract-invalid-output` | the three model-reply shapes give the documented results |
| `extract-model-trouble` | a slow reply times out at `RCT_LLM_TIMEOUT` and a 500 gives exit 3 |
| `no-overlap` | a slow model run blocks only itself: a second run says `busy` and the fast lane keeps working |
| `loop-protection` | writes made by the lanes never make the next poll or run create jobs, proposals or model calls |
| `huginn-agents` | the five imported Huginn agents run the wrappers; only exit codes 2 to 4 and a script that cannot start (null exit status) reach the Trigger (0, 1 and an idle `act` do not) and the digest email reaches Mailpit |
| `huginn-schedule` | Huginn's own scheduler runs the imported poll agent every minute, with nothing triggering it from outside |

`sandbox/scenario.json` is the Huginn scenario those last two import. It uses the production paths, so
it can be imported on the real Huginn unchanged (see `docs/huginn-setup.md`, section 5).

The V2 viewer's job files (apply, reject, edit and prompt) were also generated by the real viewer
code and processed by the worker in this stack; that one-off check is described in the slice file
rather than kept as a scenario, because the viewer is a separate PHP application.

## Things that behave differently from what you might expect

- **Same-second ETags.** Nextcloud 35 gives two writes to one file within the same second the same
  ETag, even when the size differs. A stale `If-Match` is then accepted. The scenarios that need a
  conflict wait 1.2 s between the writes for that reason. In real use this means the worker's
  conflict check protects against edits seconds apart, not milliseconds apart.
- **Asynchronous delivery.** Huginn runs `receive` and sends the digest through its delayed-job
  queue, so the harness waits for the queue to drain and polls Mailpit for up to about 90 seconds.
- **Huginn's seed agents.** A fresh Huginn comes with demo agents. `e2e.py setup` deletes them
  before importing the five RCT agents and sets every schedule to `never`, so only the tests run
  anything.

## What this does not cover

- The real host: YunoHost, the `/nextcloud` subpath, SSO and app passwords, systemd, the Huginn web
  form, and Huginn's and Nextcloud's versions there.
- The Nextcloud Text editor. A PUT is a close stand-in, not proof that saving in the browser keeps
  the ETag and the HTML comments the worker relies on. One manual check remains.
- Real model quality and speed. The stub proves the protocol, not the bake-off. A `real-llm` profile
  (the LocalAI image with one tiny model, to settle whether JSON mode is accepted) is planned and
  not built.
- Remote providers (`escalate`) and the spend ledger, which no slice has built yet.
- TLS (stage B in the slice file). The worker's https rule is covered by its unit tests.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| `Docker is not reachable` | add yourself to the `docker` group and start a new shell, or prefix with `sg docker -c '...'` |
| `Port 18080 is already in use` | free it, or set `SANDBOX_NEXTCLOUD_PORT` to another port |
| A service is not healthy after 5 minutes | `run.sh` prints its last 50 log lines and leaves the stack up; read `./run.sh logs SERVICE` |
| One scenario fails | run it alone: `./run.sh test NAME`; it prints expected and actual. Do not rerun everything first |
| `huginn-agents` fails after a long idle time | Huginn's job queue was still busy; run it again alone |
| Out of disk | `./run.sh down`, then `docker image prune` |

## Adding a scenario

Add a function to `e2e.py` decorated with `@scenario`. Its name with `_` replaced by `-` is the
scenario name. Start from a known share with `seed()`, write files with `put(...)`, build a
viewer-style job file with `new_job(...)`, keep every wait bounded, and sleep 1.2 s before any write
that must get a different ETag from the previous one.
