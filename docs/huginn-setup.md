# Huginn setup: scheduled worker (slices H1 and W2)

Huginn only decides *when* to run. The worker's commands decide whether anything needs doing and do
the work: `poll` reindexes when a file changed, `act` carries out the owner's queued edits, accepts and
rejects, and `run` asks LocalAI (`docs/slices/huginn-1-scheduled-reindex.md`,
`docs/slices/worker-2-job-actions.md`). If Huginn stops, the viewer keeps showing the last `index.json`
and queued jobs simply wait.

How much of this is proven: the agent options, event fields, JSONPath rule and digest email below
were run against a real Huginn in the Docker sandbox (`sandbox/`, slice S1). Steps that touch the
real host (systemd, YunoHost, the real Nextcloud login, the Huginn web form) are marked **host-only**:
the sandbox cannot check them, so treat the first run on the host as the test. If an option name
differs in your Huginn version, trust the agent's help panel and note the difference here.

## 1. What runs where

Two servers are involved. The **automation host** runs Nextcloud and Huginn. The **app server** runs
the CakePHP viewer. This slice installs the worker on the automation host, because Huginn can only
run commands on its own host. The viewer reads `index.json` from Nextcloud over WebDAV, so the two
servers never talk to each other.

Since slice V2 the viewer also **writes**: Accept, Reject, Mark done, notes and questions each create one
new file in the share's `jobs/` folder (see "Viewer write access" in section 8). The Nextcloud account
the viewer uses (`SHARE_WEBDAV_USER`) must therefore be able to **edit the shared folder**, not only read it.

```
Huginn Shell Command Agent  every 5 minutes     rct-poll.sh   reindex when an ETag changed
Huginn Shell Command Agent  every minute        rct-act.sh    fast lane: edits, accept, reject (no model)
Huginn Shell Command Agent  every 5 minutes     rct-run.sh    slow lane: one LocalAI job per run
   each runs /opt/rct/worker/bin/<script>       (no arguments, no event data)
      reads /etc/rct/env                        (paths and URLs, no secrets)
      python -m rct <command> --webdav          (reindexes after any lane that changed something)
   each emits an event: exit_status, output, errors
Huginn Trigger Agent        keeps only exit_status > 1, writes a short message
Huginn Email Digest Agent   hourly; sends one email only if failures are queued
```

Exit codes: `0` ok or unchanged or idle or busy, `1` ok but problems or a failed job are listed in the
index (not an alert, see the viewer), `2` config error, `3` share or LocalAI unreachable or refused,
`4` write conflict.

The lanes use separate locks: a long `run` (the model can take minutes) never delays `act`, and a
lane that finds its own lock held prints `busy` and exits `0`.

## 2. Automation host preparation (once)

Run these on the automation host unless a step says otherwise. The worker needs Python 3.9 or newer
(tested on 3.12) and `python3-venv` (`sudo apt install python3-venv`). It needs nothing else from
the app server.

Huginn runs on the host (not in a container) as the user `huginn`, from `/var/www/huginn`
(YunoHost's layout; `ps -eo user,args | grep -i '[h]uginn' | head -3` confirms it). The agent's
command runs as that user, so it must read the password and write the state folder. If Huginn ever
runs in a container instead, the host paths below are not visible to it; use the cron fallback in
section 6.

**0. Check the host first** (read-only, changes nothing; the SMTP password is not printed):

```
python3 --version
git --version
python3 -m venv --help > /dev/null 2>&1 && echo venv-ok || echo venv-MISSING
curl -sI https://next.crowhollow.team/nextcloud/remote.php/dav/ | head -1
sudo grep -E '^(ENABLE_INSECURE_AGENTS|SMTP_SERVER|SMTP_PORT|EMAIL_FROM_ADDRESS)=' /var/www/huginn/.env
systemctl cat 'huginn*' 2>&1 | grep -E '^# /|^User=|Protect|ReadWrite|ReadOnly|PrivateTmp'
ls -ld /etc/rct /opt/rct /var/lib/rct 2>&1
```

Expect a git version, `venv-ok` and `401` (Nextcloud is reachable and wants a login). The `grep`
shows whether Shell Command agents and email are already configured. The `systemctl` line shows
any sandbox settings (`ProtectSystem`, `ProtectHome`, `ReadWritePaths`) that could block the worker
later; none listed means none set. The three paths should not exist yet.

**1. Get the worker.** The repository is public, so clone it on the automation host (needs `git`).
Root owns the code, so the `huginn` user cannot edit what it runs:

```
sudo git clone --depth 1 https://github.com/cwethm/refer-cheat-to-do.git /opt/rct/repo
sudo ln -s /opt/rct/repo/worker /opt/rct/worker
sudo python3 -m venv /opt/rct/venv
sudo /opt/rct/venv/bin/pip install -r /opt/rct/worker/requirements.txt
```

To update the worker later: `sudo git -C /opt/rct/repo pull --ff-only`, then
`ls -l /opt/rct/worker/bin/` to see the wrappers a new version added (the agents fail with a null
`exit_status` until the wrapper they call exists). The venv stays. If the
repository ever becomes private, copy `worker/` over with `tar` and `scp` instead.

**2. The bot's app password.** Use a second app password for this host so either can be revoked
alone (Nextcloud: sign in as the bot, Personal settings > Security > Devices & sessions). Put it
in a file through an editor, not on a command line, so it stays out of shell history:

```
sudo install -d -m 755 /etc/rct
sudo install -o huginn -m 600 /dev/null /etc/rct/poll-password
sudo nano /etc/rct/poll-password
```

One line, the password only.

**3. A folder for the change-detection state** (hashes and a timestamp only):

```
sudo install -d -o huginn -m 700 /var/lib/rct
```

**4. The settings file.** Copy the example, then set the URL, user and root. Use the same values as
the viewer's `SHARE_WEBDAV_*` settings, and the public `https` URL of Nextcloud:

```
sudo install -o root -m 644 /opt/rct/worker/rct.env.example /etc/rct/env
sudo nano /etc/rct/env
```

`rct-poll.sh` refuses an env file that is not owned by root or the running user, or that anyone
else can write. Do not put the password in it. The `RCT_LLM_*` lines are used by `run` and `extract`
(section 10); `poll` and `act` ignore them. Set `RCT_LLM_TIMEOUT` (seconds, 5 to 7200) to the
longest a model may take on this CPU-only machine.

**5. Test it as the Huginn user before touching Huginn:**

```
sudo -u huginn /opt/rct/worker/bin/rct-poll.sh; echo "exit $?"
sudo -u huginn /opt/rct/worker/bin/rct-poll.sh; echo "exit $?"
sudo -u huginn /opt/rct/worker/bin/rct-act.sh; echo "exit $?"
```

The first run prints `indexed N record(s), M problem(s)` and exits `0`. The second prints
`unchanged`, and `act` prints `idle`. If any fails, fix it here; Huginn adds nothing that helps. A user
with no login shell still works with `sudo -u`. (If `sudo -u huginn` is refused for your login, open a
root shell with `sudo su` first.)

## 3. Allow Shell Command agents

Huginn disables Shell Command agents unless its own `.env` (`/var/www/huginn/.env`) has:

```
ENABLE_INSECURE_AGENTS=true
```

Restart both Huginn services after changing it: `sudo systemctl restart huginn-jobs huginn-web`
(on YunoHost; `systemctl list-units --all 'huginn*'` lists them).
This is acceptable here because the command is one fixed path, no event data is interpolated into
it, and only the owner can edit agents on a single-user host.
Do not turn this on for a Huginn that other people can log in to.

Huginn runs every agent check inside a delayed job that it treats as stuck after
`DELAYED_JOB_MAX_RUNTIME` minutes (default `2`). A `run` that waits on a slow model can take longer
than that. If model calls can exceed two minutes, set `DELAYED_JOB_MAX_RUNTIME` in the same `.env` to
more than `RCT_LLM_TIMEOUT` in minutes and restart. The lane lock keeps a duplicate from running
twice, but a killed run would leave its job `running` until its lease expires (twice `RCT_LLM_TIMEOUT`
plus a margin), after which the next `run` retries it.

## 4. Email from Huginn (only for the digest)

The Email Digest Agent needs SMTP in Huginn's own `.env` (`/var/www/huginn/.env`): `SMTP_DOMAIN`,
`SMTP_USER_NAME`, `SMTP_PASSWORD`, `SMTP_SERVER`, `SMTP_PORT`, `SMTP_AUTHENTICATION`,
`SMTP_ENABLE_STARTTLS_AUTO` and `EMAIL_FROM_ADDRESS`. Restart Huginn afterwards. The mail goes to
the address on your Huginn account unless the agent sets `recipients`.

## 5. The five agents

**Fastest: import the scenario.** `sandbox/scenario.json` holds all five agents wired together, with
the production paths (`/opt/rct/worker/bin/...`), so nothing needs retyping. In Huginn: Scenarios >
Import, then upload that file (or paste the raw GitHub URL of `sandbox/scenario.json`). The same file
imported headless in the sandbox, with Huginn's own `ScenarioImport`, created the five agents with the
schedules below and ran them (verified). Clicking through the import form is **host-only**. Afterwards
open each agent once and check that its help panel accepts the options.

To build them by hand instead, create them in this order so each can pick the previous ones as its
source. All three Shell Command agents have "Keep events for" set to **1 day**: they emit an event on
every run, and the useful ones are failures.

### 5.1 Shell Command Agents: "RCT poll", "RCT act", "RCT run"

| Agent | Schedule | `command` | What it does |
| --- | --- | --- | --- |
| RCT poll | Every 5m | `/opt/rct/worker/bin/rct-poll.sh` | reindexes when a file changed |
| RCT act | Every 1m | `/opt/rct/worker/bin/rct-act.sh` | up to 20 queued edits, accepts and rejects, no model |
| RCT run | Every 5m | `/opt/rct/worker/bin/rct-run.sh` | one LocalAI job: a thread question, then a waiting inbox job, then a new inbox note |

```json
{
  "path": "/opt/rct/worker",
  "command": "/opt/rct/worker/bin/rct-poll.sh",
  "suppress_on_failure": false,
  "suppress_on_empty_output": false,
  "expected_update_period_in_days": "1"
}
```

Use the same options for the other two, changing only `command`. `suppress_on_failure` must stay
`false`, otherwise a failing run emits nothing and no alert can fire. Do not add `{{ }}` anywhere in
`command`. If Huginn cannot start the script (a wrong path, or `/opt/rct/repo` not pulled yet so the
wrapper does not exist), the agent still emits an event, with `exit_status` null and the reason in
`errors` (for example `No such file or directory`). Section 5.2 turns that into an alert.

`rct-extract.sh` (section 10) and `rct-decide.sh` are for a person at a shell and have no agent.
`rct-decide.sh apply|reject p-0007` accepts or rejects one proposal at once, without the viewer; run
it as the `huginn` user.

### 5.2 Trigger Agent: "RCT worker failed"

Sources: "RCT poll", "RCT act" and "RCT run". Keep failures only: exit `2`, `3`, `4`, and a script
that never started (null `exit_status`). Exit `0` and `1` are not alerts (verified: `0`, `1` and an
idle `run` emit nothing; `3` and a missing script do).

```json
{
  "expected_receive_period_in_days": "1",
  "keep_event": "false",
  "message": "RCT worker failed (exit {{exit_status | default: 'none, the script did not start'}}): {{command}} {{errors}} {{output}}",
  "must_match": "1",
  "rules": [
    { "type": "field>value", "path": "$.exit_status", "value": "1" },
    { "type": "regex", "path": "$.exit_status", "value": "^$" }
  ]
}
```

The rule `path` is JSONPath, so it must start with `$.`. A bare `exit_status` matches nothing and the
agent then never fires. `must_match` of `1` means either rule is enough. The first rule alone misses
a script that could not start, because a null status counts as `0` there; the second rule matches
only an empty (null) status.

### 5.3 Email Digest Agent: "RCT failure digest"

Source: "RCT worker failed". Schedule: **Every 1h**. However many runs fail in an hour, you get one
email, and none in an hour without failures. The mail is queued in Huginn's job queue and can arrive
a minute after the digest runs.

```json
{
  "subject": "RCT worker: failures in the last hour",
  "headline": "The viewer is showing the last good index. Each run retries by itself.",
  "expected_receive_period_in_days": "1"
}
```

## 6. Cron fallback (Huginn in a container, or not wanted)

`rct-poll.sh` works the same from cron, on the automation host or any host that can reach Nextcloud
over `https` and has steps 1 to 4 of section 2 done. `> /dev/null` discards the routine `unchanged` lines, so
cron mails you only stderr, which is where failures are written:

```
*/5 * * * * /opt/rct/worker/bin/rct-poll.sh > /dev/null
* * * * * /opt/rct/worker/bin/rct-act.sh > /dev/null
*/5 * * * * /opt/rct/worker/bin/rct-run.sh > /dev/null
```

Put them in the crontab of the user that owns `/etc/rct/poll-password` and `/var/lib/rct`. Cron has
no failure digest; it mails you whatever the scripts write to stderr.

## 7. Smoke test (once)

1. Run the poll twice and `act` once by hand (section 2, step 5). Expect `indexed...`, `unchanged`, `idle`.
2. In the Huginn agents list, run "RCT poll" once with "Run". Its event should show `exit_status: 0`
   and `output: unchanged`. Do the same for "RCT act" (`output: idle`).
3. In Nextcloud, edit a task title and save. Within 5 minutes the new title shows in `/app`.
4. Leave it idle for a few intervals. In Nextcloud, `index.json` > Versions must show no new version.
   `act` and `run` on an empty queue write nothing and read no file bodies.
5. Once the viewer's write actions are deployed: in `/app`, change a task's status. Within about a
   minute the job turns `done` in the Queue and the new status shows. Add an inbox note
   (`inbox/some-idea.md`), wait for "RCT run", and look for a pending proposal; accept it in the
   viewer and `act` creates the task.
6. Break it on purpose: in `/etc/rct/env` set `RCT_WEBDAV_URL=https://127.0.0.1:9/dav` (nothing
   listens there). The next poll exits `3` and the Trigger Agent emits a message. To avoid waiting
   an hour, run "RCT failure digest" once with "Run" and check the email arrives. Restore the URL;
   the next poll recovers by itself and no more emails follow. Do not break it with a wrong user or
   password: repeated failed logins can trip Nextcloud's brute-force protection for this host.

## 8. Behaviour to know

- Change detection compares the server's ETags for the files in `tasks`, `threads`, `jobs` and
  `proposals`. `index.json` is never part of it, so the worker's own write cannot start another run.
  Any later slice whose worker writes into those folders must exclude its own output the same way.
- The state file is only a cache. Delete `/var/lib/rct/poll.json` to force one reindex. It is also
  the way to republish if someone deletes `index.json` by hand.
- A failed run does not update the state, so the next poll retries.
- An edit made while a reindex runs is picked up one interval later.
- A poll that starts while another still runs prints `busy` and exits `0`. `act` and `run` have their
  own locks, so a slow model call never blocks the fast lane.
- A lane that changed something reindexes straight afterwards, so a job's new status shows in the
  viewer without waiting for the next poll.
- **Viewer write access.** The bot account needs **edit** rights on the shared folder: the worker
  edits tasks, threads and proposals as the bot, and the viewer creates job files as the bot. The
  viewer only ever creates new `jobs/j-NNNN.md` files, written so that an existing file is never
  replaced, and never changes a task, thread, proposal or `index.json`. A viewer pointed at a
  read-only share still shows everything, and each action fails with "the share is unavailable".
- A viewer job waits in `jobs/` until a lane picks it up: Accept, Reject, Mark done and notes are
  handled by `act` (about a minute), questions by `run` (up to one `run` interval plus the model's
  time). The viewer's Queue view flags a job that waits much longer than that, which usually means
  the lane's cron line or Huginn agent is not running.
- Nextcloud's ETag has one-second granularity: two writes in the same second to one file keep the
  same ETag, so a stale `If-Match` can be accepted if a person saves within the same second as the
  worker's own write. The worker's conflict check is therefore best effort at that scale; it
  protects against edits made seconds apart, not milliseconds apart. Verified on Nextcloud 35.0.3.
- Nothing goes to a remote AI. `escalate` jobs are left queued until a later slice builds them.

## 9. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Agent error "shell command agents are disabled" | `ENABLE_INSECURE_AGENTS=true` missing or Huginn not restarted |
| Events with `exit_status: null` and `errors: No such file or directory` | Huginn could not start the script: `/opt/rct/repo` was not pulled after an update (`ls -l /opt/rct/worker/bin/` should list `rct-poll.sh`, `rct-act.sh`, `rct-run.sh`), or the agent's `command` path is wrong |
| Events with `exit_status: 2` | `/etc/rct/env` missing, writable by others, or `RCT_PYTHON` wrong; read `errors` |
| `exit_status: 3` and a 401 message | The app password is wrong or revoked; update `/etc/rct/poll-password` |
| `exit_status: 3` mentioning ETag | The share did not return ETags for a listing; the poll cannot detect changes safely |
| `exit_status: 4` repeatedly | Something else keeps writing `index.json`; check Nextcloud's activity for `index.json` |
| Poll says `indexed 0 record(s)` or the viewer is empty, no errors | `RCT_WEBDAV_ROOT` does not match the viewer's `SHARE_WEBDAV_ROOT`: a folder that does not exist counts as empty, it is not an error |
| Viewer never updates, no failures | Huginn not running, or the agent is disabled; run `rct-poll.sh` by hand |
| Works with `sudo -u huginn` but fails inside Huginn with "permission denied" | Huginn's service sandbox (systemd hardening) may block `/etc/rct` or `/var/lib/rct`; check `systemctl cat` for the Huginn services and allow those paths |
| `exit_status: 3` only from Huginn | The automation host cannot reach Nextcloud's public URL; run `curl -I` on it with the `RCT_WEBDAV_URL` |
| `extract` says `status 401` | LocalAI now needs a key: create the key file and set `RCT_LLM_KEY_FILE` (section 10) |
| `extract` says `unreachable or timed out` | Wrong `RCT_LLM_URL`, LocalAI down, or the model needs longer than `RCT_LLM_TIMEOUT` (it loads on the first request) |
| `extract` says `status 500` or `backend not found` | LocalAI cannot load the model; check its Models and Backends pages, not the worker |
| `extract` says the reply was invalid twice | The model ignores the format. Try `RCT_LLM_JSON_MODE=off`, or a model with an Instruct build |
| `act` or `run` says `busy` every time | Another run holds the lane lock. Locks are released when a process ends, so look for a stuck `python -m rct` process with `ps`, or a Huginn job that never finishes |
| A job stays `queued` | `act` or `run` is not scheduled, or the Trigger Agent is hiding a failure; run the wrapper by hand. `escalate` jobs stay queued by design |
| A job is `failed` with `reason: stale` | The note a proposal was made from changed after the proposal was created, so accepting it would act on old text. Nothing was changed; the proposal is marked `stale`. Run the inbox note again |
| A job is `failed` with `reason: conflict` | The target file kept changing while the worker tried to write it (two attempts). Nothing was lost; retry from the viewer |
| A job is `failed` with `reason: invalid job` | The job file's front matter is wrong or it names an unknown kind; the index lists it under `problems` |
| `run` exits `3` and the job keeps retrying | LocalAI is down or the model is not loaded; after 3 attempts the job is marked `failed` with `reason: gave up after 3 attempts` |

## 10. Comparing LocalAI models (dry run)

`extract` sends one note to LocalAI, prints the tasks it finds and the timing, and writes nothing,
so it is safe to try on real notes. This section needs this slice merged and pulled
(`sudo git -C /opt/rct/repo pull --ff-only`). Do the steps in a root shell (`sudo su`).

1. Add the LocalAI settings to the env file (replace the host with your own):

   ```
   printf '%s\n' 'RCT_LLM_URL=https://localai.example.com' 'RCT_LLM_MODEL=qwen3-vl-8b-instruct' | tee -a /etc/rct/env > /dev/null
   ```

2. Save a real note in a file, for example `nano /root/note1.md`. Keep each note under 4096 bytes;
   longer notes are refused, not cut.
3. Run it twice and ignore the first result: LocalAI loads the model on the first request, so that
   call is slower than a normal one.

   ```
   /opt/rct/worker/bin/rct-extract.sh /root/note1.md
   ```

4. Read the output: the numbered tasks, then one `attempt` line with seconds, tokens and
   tokens per second. `attempt 2` means the first reply was invalid and was retried.
5. To try another model, change `RCT_LLM_MODEL` in `/etc/rct/env` and repeat on the same notes.
   For about 10 notes per model, write down: seconds per note, tasks missed, tasks invented, and
   whether the first reply was valid. A model that takes minutes per note is fine for a background
   inbox but not for anything you wait on.

Nothing secret is in `/etc/rct/env`. When you protect LocalAI with an API key, store the key in its
own file and point the env file at it. Create the file the same way as the password file in
section 2: `install -m 600 /dev/null /etc/rct/llm-key`, edit it to hold only the key, then add
`RCT_LLM_KEY_FILE=/etc/rct/llm-key`. If the later scheduled `run` agent executes as `huginn`, that
user must own the key file (`chown huginn /etc/rct/llm-key`). No code change is needed.
