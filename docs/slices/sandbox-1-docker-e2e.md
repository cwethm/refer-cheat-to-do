# Slice S1: Docker sandbox for end-to-end tests

## Status

Proposed. Awaiting owner approval before anything is built. Follows `development-slice-protocol.md`.
Governed by `docs/plan-nextcloud-huginn.md`. Builds on W1 (worker, `Share`), H1 (Huginn agents),
L1 (`extract`). Single user for now.

## 5.1 Slice name

A throwaway Docker stack (real Nextcloud, real Huginn, a stub or tiny LocalAI, a mail catcher) and a
scripted end-to-end run against it (S1).

## 5.2 Objective

Today every integration claim about Huginn and Nextcloud is checked by the owner, by hand, on the
production host. The worker is tested only against stub servers that I wrote, so a wrong guess in
the stub is invisible. S1 gives the repo a real Nextcloud and a real Huginn that anyone can start
with one command, so the unknowns below are settled by running them, and later slices (L1 `run`,
`apply`, `reject`) can be proven end to end before they reach the production host.

## 5.3 User-visible outcome

1. `sandbox/run.sh` starts the stack, seeds a share from `samples/RCT-test`, runs the end-to-end
   scenarios and prints a pass/fail list. `sandbox/run.sh down` removes everything, including volumes.
2. `sandbox/scenario.json` is a Huginn scenario export (the three H1 agents, with the same paths as
   production). The owner can import it on the real Huginn in one step instead of building three
   agents by hand.
3. `docs/huginn-setup.md` is corrected wherever the sandbox shows the written steps were wrong.

## 5.4 Included scope

1. **`sandbox/compose.yml`**, bound to `127.0.0.1` only, with throwaway credentials:
   - `nextcloud`: the official image, SQLite, unattended install, a `bot-in-space` user and a
     `BotShare/RCT-test` folder.
   - `db`: MySQL for Huginn (the official Huginn compose example uses MySQL 8.4).
   - `huginn-web` and `huginn-threaded`: built from the official `huginn-single-process` image plus
     `python3` and the worker, with `ENABLE_INSECURE_AGENTS=true` (needed for the Shell Command agent)
     and the same paths as production: `/opt/rct/worker`, `/opt/rct/venv`, `/etc/rct/env`,
     `/var/lib/rct`. The agent JSON therefore needs no change between sandbox and host.
   - `llm`: a small stub that speaks the OpenAI chat API with canned replies (a good reply, an
     invalid one, a slow one, an error). Optional `real-llm` profile: the LocalAI image with one
     tiny model, to settle whether `response_format` JSON mode is accepted.
   - `mailpit`: an SMTP catcher so the Email Digest agent can be checked without sending mail.
2. **Network design (stage A).** The worker refuses plain `http` except to `localhost`. The Huginn
   containers share the Nextcloud container's network namespace, so the worker reaches
   `http://localhost/remote.php/dav/files/bot-in-space` unchanged. No worker code is relaxed for
   the sandbox. Stage B (a TLS proxy with a local CA and the `/nextcloud` subpath, as on YunoHost)
   is listed under Decisions.
3. **`sandbox/run.sh` and `sandbox/e2e.py`.** Shell brings the stack up and waits for health. The
   Python runner (stdlib only, the same style as the worker tests) drives the scenarios in 5.10
   using WebDAV for edits and `docker compose exec` for worker and Huginn commands.
4. **Headless Huginn setup.** The scenario is imported with `rails runner` using Huginn's own
   `ScenarioImport` class (`set_user`, `data=`, `valid?`, `import`), not by clicking. Agents are run
   with `agent.check` so tests do not wait for the 5 minute schedule.
5. **`sandbox/README.md`**: requirements (Docker with Compose v2), commands, ports, how to read
   a failure, how to add a scenario.
6. **Findings.** What the run shows about Huginn option names, event fields, ETag behaviour and JSON
   mode is written back to `docs/huginn-setup.md` and this file.

## 5.5 Excluded scope

- No production data, hostnames, credentials or SSH details. The repo is public.
- No change to `.devcontainer/` (the old CakePHP app, with its own database and secret).
- The CakePHP viewer and its Playwright tests. They run on a separate server and have their own
  suite.
- A GitHub Codespaces setup. Local Docker is enough, and the sandbox is plain Compose so it can move
  to a Codespace later without change.
- A required CI job. See Decisions.
- No worker behaviour change. If the sandbox finds a bug, the fix is its own commit with its own
  unit test.
- Real model quality and speed. A tiny model proves the protocol, not the bake-off.

## 5.6 Dependencies

- Docker Engine and Compose v2 on the developer machine (installed here: Docker 29.1.3, Compose
  2.40.3; 32 CPUs, 30 GiB RAM, 380 GiB free).
- Official images: `nextcloud`, Huginn `huginn-single-process`, `mysql`, `axllent/mailpit`; the
  stub is built from `sandbox/`. Tags are pinned and recorded in `compose.yml`.
- The worker as it is on `main` (poll, reindex, extract, wrappers).

## 5.7 Data changes

None to the share schema. The sandbox holds only throwaway volumes created by `run.sh` and removed
by `run.sh down`. Nothing is written outside `sandbox/` except Docker's own images and volumes.

## 5.8 Security / authorization rules

- Every published port binds to `127.0.0.1`. Nothing is reachable from another machine.
- Credentials are fixed, obvious throwaways committed in `sandbox/`. They protect nothing, and the
  stack is never exposed. No real password, token, key or hostname appears in any file.
- No secret from this repo's CI or devcontainer (including `AKAMAI_DB_PASSWORD`) is read.
- Huginn runs with `ENABLE_INSECURE_AGENTS=true` only inside the sandbox. The production host
  already needs it for the Shell Command agent; that decision is documented in `huginn-setup.md`.
- The runner never reaches the network except for image pulls and `127.0.0.1`.
- The runner is not run as root and does not use `sudo`. It needs only the `docker` group.

## 5.9 Failure conditions

| Condition | Behaviour |
| --- | --- |
| Docker not reachable | `run.sh` exits 2 with the one-line fix (`docker` group, restart the shell) |
| Image pull fails or is slow | `run.sh` exits 2 and names the image |
| A service is not healthy in 5 minutes | `run.sh` prints that service's last 50 log lines, exits 1, keeps the stack for inspection |
| A scenario fails | the runner prints expected vs actual, continues, exits 1 at the end |
| A previous run left volumes | `run.sh` starts from a clean state unless `--keep` is given |
| Port in use | `run.sh` exits 2 and names the port; ports are set in one `.env` |

## 5.10 Test plan

The sandbox is the test. Scenarios, each independent and repeatable from a clean seed:

1. **Share and ETags.** `PROPFIND` returns `getetag`; a `PUT` changes it; `If-Match` with a stale
   ETag gives 412; `If-None-Match: *` on an existing file gives 412. (The worker's conflict and
   create rules rest on these.)
2. **Poll cycle.** First `rct-poll.sh` reindexes the seed; the second reports `unchanged` and reads
   no file bodies; a `PUT` to a task is picked up by the next poll; the index reflects it.
3. **Write conflict.** A second writer changes `index.json` between the worker's read and write;
   the worker exits 4 and overwrites nothing.
4. **Failure path.** With a wrong password the poll exits 3 and the share is untouched.
5. **Huginn agents.** After the headless import: "RCT poll" emits an event with `exit_status`;
   "RCT poll failed" fires for exit 3 and not for 0 or 1; "RCT failure digest" delivers one email
   to Mailpit for several failures. Confirms the option and event field names in `huginn-setup.md`.
6. **No overlap.** Two simultaneous polls: one runs, the other exits 0 with `busy`.
7. **Extract against the stub.** Good, fenced, invalid-then-valid, invalid-twice, slow (timeout) and
   error replies give the documented exit codes. Exit 3 reaches the Huginn failure path.
8. **Real tiny model (`real-llm` profile, optional).** Whether `response_format` is accepted by the
   backend; one note produces a validated reply or a clean refusal.
9. **Loop protection.** The worker's own writes to `index.json` do not make the next poll run again.

Scenarios for L1 `run`, `apply` and `reject` are added to the same runner as those commands are
built.

## 5.11 Rollback / reversal notes

`sandbox/run.sh down` removes the containers and volumes. Deleting `sandbox/` and this contract
reverts the slice; nothing else depends on it. Docker images stay in the local cache until
`docker image prune`.

## 5.12 Completion criteria

- `sandbox/run.sh` goes from nothing to a pass/fail report with one command on a machine that has
  only Docker, in under 10 minutes on first run and under 3 on later runs.
- Scenarios 1 to 7 and 9 pass, or each failure is a recorded finding with a follow-up.
- `docs/huginn-setup.md` matches what Huginn really accepted, and says which of its steps are
  verified in the sandbox and which only on the host.
- `sandbox/scenario.json` imports cleanly in the sandbox Huginn, with the same paths as production.
- Nothing in the repo contains a real hostname, credential or key. All existing suites still pass.

## Honest limits

The sandbox cannot settle these; they stay with the owner on the real host:

- **The Nextcloud Text editor.** Whether saving in the web editor changes the ETag at the moment
  the poll expects needs a browser session. A `PUT` is a close stand-in, not proof. One manual check
  remains (edit a task in Text, wait one poll, see it in the viewer).
- **YunoHost specifics**: the `/nextcloud` subpath, its reverse proxy, SSO and app passwords.
- **Real model quality and speed** on the CPU-only machine. That is the bake-off.
- **Version drift.** The sandbox pins versions; the host runs whatever YunoHost installed.

## Decisions

1. **Plain Compose, no Codespace for now.** Docker is installed locally. (Recommended. A Codespace
   needs a token scope I do not have, and Compose moves there unchanged.)
2. **Huginn's own image, with Python added**, rather than a hand-made Ruby image, to stay close
   to what runs on the host. (Recommended.)
3. **Stage A first: shared network namespace over plain `http://localhost`.** Stage B adds TLS and
   the subpath. (Recommended: build A, then B only if the owner wants the https and `/nextcloud`
   path proven, since the worker already enforces https in unit tests.)
4. **Stub LocalAI by default; real LocalAI only under a profile.** Keeps the default run fast and
   deterministic. (Recommended.)
5. **Not in CI yet.** Large images and timing make a required job flaky. After a few clean local runs
   it can become a separate, non-required workflow. (Recommended.)

### Open for the owner

- The Nextcloud and Huginn versions on the host, so the sandbox pins the same major versions.
  On the host: `sudo -u www-data php /var/www/nextcloud/occ status` (the path may differ on
  YunoHost) and `git -C /var/www/huginn describe --tags 2>/dev/null || cat /var/www/huginn/VERSION`.
  Without them the sandbox uses current stable releases.
- Which database Huginn uses on the host (MySQL or PostgreSQL). The sandbox defaults to MySQL.
