# Slice S1: Docker sandbox for end-to-end tests

## Status

Built, awaiting owner review. Follows `development-slice-protocol.md`. Governed by
`docs/plan-nextcloud-huginn.md`. Builds on W1 (worker, `Share`), H1 (Huginn agents), L1 (`extract`)
and W2 (`act` and `run` lanes). Single user for now.

Completion is recorded in "Outcome and findings" at the end. Two parts of the original plan were not
built: the `real-llm` profile and stage B (TLS and the `/nextcloud` subpath). Both are listed there.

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
2. `sandbox/scenario.json` is a Huginn scenario export (the five agents: poll, act, run, a failure
   Trigger and an Email Digest, with the same paths as production). The owner can import it on the
   real Huginn in one step instead of building the agents by hand.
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
- Real model quality and speed. A tiny model proves the protocol, not real quality or speed.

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

The sandbox is the test. `sandbox/e2e.py` has 14 scenarios, each independent and repeatable from a
clean seed (`./run.sh test NAME` runs one). Against the original plan:

| # | Planned | Built as | State |
| --- | --- | --- | --- |
| 1 | Share and ETags | `nextcloud-contract` | built, passes |
| 2 | Poll cycle | `poll-cycle` | built, passes |
| 3 | Write conflict | `write-conflict` (a job file edited between read and write) | built, passes |
| 4 | Failure path | `wrong-password` | built, passes |
| 5 | Huginn agents | `huginn-agents`, plus `huginn-schedule` for the scheduler | built, pass |
| 6 | No overlap | `no-overlap` (a slow model run blocks only itself) | built, passes |
| 7 | Extract against the stub | `extract-good`, `extract-fenced-and-empty`, `extract-invalid-output`, `extract-model-trouble` | built, pass |
| 8 | Real tiny model (`real-llm` profile) | none | **not built** |
| 9 | Loop protection | `loop-protection` | built, passes |
| W2 | `act` and `run` (added) | `act-jobs`, `prompt-and-answer` | built, pass |

Not a scenario, but done once: the real V2 viewer code (`ShareJobService`) generated job files for
apply, reject, edit (set status and append note) and prompt; the worker handled all five, with no
index problems. The viewer is a separate PHP application with its own suite, so this stays out of
the runner.

## 5.11 Rollback / reversal notes

`sandbox/run.sh down` removes the containers and volumes. Deleting `sandbox/` and this contract
reverts the slice; nothing else depends on it. Docker images stay in the local cache until
`docker image prune`.

## 5.12 Completion criteria

- [x] `sandbox/run.sh` goes from nothing to a pass/fail report with one command on a machine that has
  only Docker. Measured here from a clean start (no containers or volumes), with the base images
  already pulled: about 4.5 minutes with the Huginn image cached, about 6.5 minutes when it rebuilds
  that 3 GB image. Both ran all 14 scenarios, which are most of the time (about 5 minutes, mostly the
  two Huginn scenarios at about a minute each, because Huginn's job queue is asynchronous). The
  first-ever run also downloads several GB of images; I did not time that, it depends on the
  network. The original "under 3 minutes on later runs" was not met.
- [x] Scenarios 1 to 7 and 9 pass (see 5.10; scenario 8 is not built).
- [x] `docs/huginn-setup.md` matches what Huginn really accepted, and says which steps are verified in
  the sandbox and which only on the host.
- [x] `sandbox/scenario.json` imports cleanly in the sandbox Huginn with `ScenarioImport` and the
  scheduler runs the agents it creates. The web-form import is host-only.
- [x] Nothing in the repo contains a real credential or key, and this slice adds no hostname. The
  worker suite (152 tests) passes.

## Outcome and findings

Built: `sandbox/compose.yml`, `Dockerfile.huginn`, `rct.env`, `llm/server.py`, `scenario.json`,
`run.sh`, `e2e.py` (14 scenarios) and `README.md`. All 14 pass, in one full run and in a clean
from-scratch `run.sh`.

What running the real stack found, none of which the stub-based unit tests could have shown:

1. **Nextcloud ETags have one-second granularity.** Two writes to one file in the same second keep
   the same ETag, even when the size differs (12 of 12 trials on Nextcloud 35.0.3). A stale
   `If-Match` is then accepted (204 instead of 412). Writes at least a second apart behave correctly.
   Consequence: the worker's conflict check is reliable for edits seconds apart, not within one
   second. The scenarios sleep 1.2 s between writes that must differ, and `huginn-setup.md` says so.
2. **A race in the worker, fixed in W2.** A poll that ran in the same second as a lane's last write
   could index a job as `running` and then see an "unchanged" fingerprint, leaving the index stale.
   A lane that changed something now forces a reindex (commit `7c7ef81` on `worker-actions`, with a
   unit test that fails without it).
3. **The Trigger rule path must be JSONPath** (`$.exit_status`). The merged runbook said
   `exit_status`, which matches nothing, so the alert would never have fired. Fixed in
   `huginn-setup.md` and `scenario.json`.
4. **Huginn needs `python3-venv` added to run the worker** in its image (no `ensurepip`), and a
   Shell Command agent needs `ENABLE_INSECURE_AGENTS=true`. A fresh Huginn also ships demo agents,
   which setup deletes before importing.
5. **Huginn's job queue is asynchronous.** Events move one hop per propagation pass (shell agent,
   then Trigger, then digest) and mail is sent from a delayed job. Anything that waits for them must
   do two passes and drain the queue; `DELAYED_JOB_MAX_RUNTIME` (minutes) bounds one job.
6. **The viewer's job files work with the worker.** Job files generated by the real V2 `ShareJobService`
   (apply, reject, edit for status and note, prompt) were all handled, with no index problems. The
   viewer's earlier "8 problems" came from a validator that predated W2.
7. **A slow or failing model never hangs a Huginn job.** A reply slower than `RCT_LLM_TIMEOUT`, or a
   500, makes `run` exit 3 within the timeout; the inbox job stays queued, and the next run retries it
   without creating a duplicate proposal.

Follow-ups, not part of this slice: the `real-llm` profile (does LocalAI accept
`response_format`), stage B (TLS and the `/nextcloud` subpath), a non-required CI workflow, and the
manual Nextcloud Text editor check.

## Honest limits

The sandbox cannot settle these; they stay with the owner on the real host:

- **The Nextcloud Text editor.** Whether saving in the web editor changes the ETag at the moment
  the poll expects needs a browser session. A `PUT` is a close stand-in, not proof. One manual check
  remains (edit a task in Text, wait one poll, see it in the viewer).
- **YunoHost specifics**: the `/nextcloud` subpath, its reverse proxy, SSO and app passwords.
- **Real model quality and speed** on the CPU-only machine. That is checked by running `extract` on real notes.
- **Version drift.** The sandbox pins versions; the host runs whatever YunoHost installed.
- **Concurrent edits inside one second.** Nextcloud itself cannot tell them apart (finding 1), so the
  sandbox can record the behaviour but no worker change can close it.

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

- The Huginn version and database on the host. The sandbox pins Nextcloud 35.0.3 (the major version
  the host runs) and the Huginn 0.3 image on MySQL 8.4. To compare, on the host:
  `git -C /var/www/huginn describe --tags 2>/dev/null || cat /var/www/huginn/VERSION`. Nothing found
  so far depends on it, but an option name that differs shows up as an error on the agent itself.
- Whether to build the deferred parts: the `real-llm` profile, stage B, a non-required CI workflow.
