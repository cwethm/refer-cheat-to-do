# Huginn setup: scheduled reindex (slice H1)

Huginn only decides *when* to run. The worker's `poll` command decides whether anything changed
and does the work (`docs/slices/huginn-1-scheduled-reindex.md`). If Huginn stops, the viewer keeps
showing the last `index.json`.

Huginn option names below are from memory of Huginn's agent help. Each agent form has a help
panel; if a name differs in your version, trust the panel and note the difference in this file.

## 1. What runs where

Two servers are involved. The **automation host** runs Nextcloud and Huginn. The **app server** runs
the CakePHP viewer. This slice installs the worker on the automation host, because Huginn can only
run commands on its own host. The viewer reads `index.json` from Nextcloud over WebDAV, so the two
servers never talk to each other.

Since slice V2 the viewer also **writes**: Accept, Reject, Mark done, notes and questions each create one
new file in the share's `jobs/` folder (see "Viewer write access" in section 8). The Nextcloud account
the viewer uses (`SHARE_WEBDAV_USER`) must therefore be able to **edit the shared folder**, not only read it.

```
Huginn Shell Command Agent  every 5 minutes
   runs /opt/rct/worker/bin/rct-poll.sh   (no arguments, no event data)
      reads /etc/rct/env                  (paths and URLs, no secrets)
      python -m rct poll --webdav         (lists the share; reindexes only if an ETag changed)
   emits an event: exit_status, output, errors
Huginn Trigger Agent        keeps only exit_status > 1, writes a short message
Huginn Email Digest Agent   hourly; sends one email only if failures are queued
```

Exit codes: `0` ok or unchanged or busy, `1` ok but problems listed in the index (not an alert,
see the viewer), `2` config error, `3` share unreachable or refused, `4` write conflict.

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

To update the worker later: `sudo git -C /opt/rct/repo pull --ff-only`. The venv stays. If the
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
else can write. Do not put the password in it.

**5. Test it as the Huginn user before touching Huginn:**

```
sudo -u huginn /opt/rct/worker/bin/rct-poll.sh; echo "exit $?"
sudo -u huginn /opt/rct/worker/bin/rct-poll.sh; echo "exit $?"
```

The first run prints `indexed N record(s), M problem(s)` and exits `0`. The second prints
`unchanged`. If either fails, fix it here; Huginn adds nothing that helps. A user with no login
shell still works with `sudo -u`.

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

## 4. Email from Huginn (only for the digest)

The Email Digest Agent needs SMTP in Huginn's own `.env` (`/var/www/huginn/.env`): `SMTP_DOMAIN`,
`SMTP_USER_NAME`, `SMTP_PASSWORD`, `SMTP_SERVER`, `SMTP_PORT`, `SMTP_AUTHENTICATION`,
`SMTP_ENABLE_STARTTLS_AUTO` and `EMAIL_FROM_ADDRESS`. Restart Huginn afterwards. The mail goes to
the address on your Huginn account unless the agent sets `recipients`.

## 5. The three agents

Create them in this order so each can pick the previous one as its source.

### 5.1 Shell Command Agent: "RCT poll"

Schedule: **Every 5m**. Set "Keep events for" to **1 day**: this agent emits an event on every run
(288 a day), and the useful ones are failures.

```json
{
  "path": "/opt/rct/worker",
  "command": "/opt/rct/worker/bin/rct-poll.sh",
  "suppress_on_failure": false,
  "suppress_on_empty_output": false,
  "expected_update_period_in_days": "1"
}
```

`suppress_on_failure` must stay `false`, otherwise a failing run emits nothing and no alert can
fire. Do not add `{{ }}` anywhere in `command`. If the script path is wrong, Huginn shows an error on
the agent itself instead of an event, so also glance at the agents list now and then.

### 5.2 Trigger Agent: "RCT poll failed"

Source: "RCT poll". Keep failures only (exit `2`, `3`, `4`); exit `0` and `1` are not alerts.

```json
{
  "expected_receive_period_in_days": "1",
  "keep_event": "false",
  "message": "RCT poll failed (exit {{exit_status}}): {{errors}} {{output}}",
  "rules": [
    { "type": "field>value", "path": "exit_status", "value": "1" }
  ]
}
```

### 5.3 Email Digest Agent: "RCT failure digest"

Source: "RCT poll failed". Schedule: **Every 1h**. However many polls fail in an hour, you get one
email, and none in an hour without failures.

```json
{
  "subject": "RCT worker: failures in the last hour",
  "headline": "The viewer is showing the last good index. Each poll retries by itself.",
  "expected_receive_period_in_days": "1"
}
```

## 6. Cron fallback (Huginn in a container, or not wanted)

`rct-poll.sh` works the same from cron, on the automation host or any host that can reach Nextcloud
over `https` and has steps 1 to 4 of section 2 done. `> /dev/null` discards the routine `unchanged` lines, so
cron mails you only stderr, which is where failures are written:

```
*/5 * * * * /opt/rct/worker/bin/rct-poll.sh > /dev/null
```

Put it in the crontab of the user that owns `/etc/rct/poll-password` and `/var/lib/rct`.

## 7. Smoke test (once)

1. Run the poll twice by hand (section 2, step 5). Expect `indexed...`, then `unchanged`.
2. In the Huginn agents list, run "RCT poll" once with "Run". Its event should show `exit_status: 0`
   and `output: unchanged`.
3. In Nextcloud, edit a task title and save. Within 5 minutes the new title shows in `/app`.
4. Leave it idle for a few intervals. In Nextcloud, `index.json` > Versions must show no new version.
5. Break it on purpose: in `/etc/rct/env` set `RCT_WEBDAV_URL=https://127.0.0.1:9/dav` (nothing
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
- A poll that starts while another still runs prints `busy` and exits `0`.
- **Viewer write access.** The viewer's bot account needs edit rights on the shared folder (create
  files in `jobs/`). It only ever creates new `jobs/j-NNNN.md` files, written so that an existing file
  is never replaced, and never changes a task, thread, proposal or `index.json`. A viewer pointed at a
  read-only share still shows everything, and each action fails with "the share is unavailable". A job
  waits in `jobs/` until the next poll sees it (the new file changes the folder's ETags), so an action
  takes about one poll interval plus the worker's run time. The viewer's Queue view flags a job that
  waits much longer than that, which usually means the poll is not running.

## 9. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Agent error "shell command agents are disabled" | `ENABLE_INSECURE_AGENTS=true` missing or Huginn not restarted |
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
