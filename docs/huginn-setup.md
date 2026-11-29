# Huginn setup: scheduled reindex (slice H1)

Huginn only decides *when* to run. The worker's `poll` command decides whether anything changed
and does the work (`docs/slices/huginn-1-scheduled-reindex.md`). If Huginn stops, the viewer keeps
showing the last `index.json`.

Huginn option names below are from memory of Huginn's agent help. Each agent form has a help
panel; if a name differs in your version, trust the panel and note the difference in this file.

## 1. What runs where

```
Huginn Shell Command Agent  every 5 minutes
   runs worker/bin/rct-poll.sh            (no arguments, no event data)
      reads /etc/rct/env                  (paths and URLs, no secrets)
      python -m rct poll --webdav         (lists the share; reindexes only if an ETag changed)
   emits an event: exit_status, output, errors
Huginn Trigger Agent        keeps only exit_status > 1, writes a short message
Huginn Email Digest Agent   hourly; sends one email only if failures are queued
```

Exit codes: `0` ok or unchanged or busy, `1` ok but problems listed in the index (not an alert,
see the viewer), `2` config error, `3` share unreachable or refused, `4` write conflict.

## 2. Server preparation (once)

Find the user Huginn runs as. The agent's command runs as that user, so it needs to read the
password and write the state folder.

```
ps -eo user,args | grep -i '[h]uginn' | head -3
```

If Huginn runs in a container rather than on the host, the host paths below are not visible to it.
Use the cron fallback in section 6 instead.

In the commands below, replace `HUGINN_USER` with that user.

```
# 1. A Python environment every user can run (a home directory is usually not traversable)
sudo mkdir -p /opt/rct
sudo python3 -m venv /opt/rct/venv
sudo /opt/rct/venv/bin/pip install -r /var/www/refer-cheat-to-do/worker/requirements.txt

# 2. A private copy of the bot's app password for Huginn's user
sudo install -o HUGINN_USER -m 600 /etc/rct/password /etc/rct/poll-password
sudo chmod 755 /etc/rct

# 3. A folder for the change-detection state (hashes and a timestamp only)
sudo install -d -o HUGINN_USER -m 700 /var/lib/rct

# 4. The settings file: copy the example, then edit the URL, user and root to match your share
sudo install -o root -m 644 /var/www/refer-cheat-to-do/worker/rct.env.example /etc/rct/env
sudo nano /etc/rct/env
```

`rct-poll.sh` refuses an env file that is not owned by root or the running user, or that anyone
else can write. Do not put the password in it.

Test it as the Huginn user before touching Huginn:

```
sudo -u HUGINN_USER /var/www/refer-cheat-to-do/worker/bin/rct-poll.sh; echo "exit $?"
sudo -u HUGINN_USER /var/www/refer-cheat-to-do/worker/bin/rct-poll.sh; echo "exit $?"
```

The first run prints `indexed N record(s), M problem(s)` and exits `0`. The second prints
`unchanged`. If either fails, fix it here; Huginn adds nothing that helps.

## 3. Allow Shell Command agents

Huginn disables Shell Command agents unless its own `.env` has:

```
ENABLE_INSECURE_AGENTS=true
```

Restart Huginn after changing it. This is acceptable here because the command is one fixed path,
no event data is interpolated into it, and only the owner can edit agents on a single-user host.
Do not turn this on for a Huginn that other people can log in to.

## 4. Email from Huginn (only for the digest)

The Email Digest Agent needs SMTP in Huginn's own `.env`: `SMTP_DOMAIN`, `SMTP_USER_NAME`,
`SMTP_PASSWORD`, `SMTP_SERVER`, `SMTP_PORT`, `SMTP_AUTHENTICATION`, `SMTP_ENABLE_STARTTLS_AUTO`
and `EMAIL_FROM_ADDRESS`. Restart Huginn afterwards. The mail goes to the address on your Huginn
account unless the agent sets `recipients`.

## 5. The three agents

Create them in this order so each can pick the previous one as its source.

### 5.1 Shell Command Agent: "RCT poll"

Schedule: **Every 5m**. Set "Keep events for" to **1 day**: this agent emits an event on every run
(288 a day), and the useful ones are failures.

```json
{
  "path": "/var/www/refer-cheat-to-do/worker",
  "command": "/var/www/refer-cheat-to-do/worker/bin/rct-poll.sh",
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

## 6. Cron fallback (no Huginn, or Huginn in a container)

`rct-poll.sh` works the same from cron. `> /dev/null` discards the routine `unchanged` lines, so
cron mails you only stderr, which is where failures are written:

```
*/5 * * * * /var/www/refer-cheat-to-do/worker/bin/rct-poll.sh > /dev/null
```

Put it in the crontab of the user that owns `/etc/rct/poll-password` and `/var/lib/rct`.

## 7. Smoke test (once)

1. Run the poll twice by hand (section 2). Expect `indexed...`, then `unchanged`.
2. In the Huginn agents list, run "RCT poll" once with "Run". Its event should show `exit_status: 0`
   and `output: unchanged`.
3. In Nextcloud, edit a task title and save. Within 5 minutes the new title shows in `/app`.
4. Leave it idle for a few intervals. In Nextcloud, `index.json` > Versions must show no new version.
5. Break it on purpose: set a wrong `RCT_WEBDAV_ROOT` in `/etc/rct/env`. The next poll exits `3`,
   and within the hour one digest email arrives. Fix the setting; the next poll recovers by itself
   and the emails stop.

## 8. Behaviour to know

- Change detection compares the server's ETags for the files in `tasks`, `threads`, `jobs` and
  `proposals`. `index.json` is never part of it, so the worker's own write cannot start another run.
  Any later slice whose worker writes into those folders must exclude its own output the same way.
- The state file is only a cache. Delete `/var/lib/rct/poll.json` to force one reindex. It is also
  the way to republish if someone deletes `index.json` by hand.
- A failed run does not update the state, so the next poll retries.
- An edit made while a reindex runs is picked up one interval later.
- A poll that starts while another still runs prints `busy` and exits `0`.

## 9. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Agent error "shell command agents are disabled" | `ENABLE_INSECURE_AGENTS=true` missing or Huginn not restarted |
| Events with `exit_status: 2` | `/etc/rct/env` missing, writable by others, or `RCT_PYTHON` wrong; read `errors` |
| `exit_status: 3` and a 401 message | The app password is wrong or revoked; update `/etc/rct/poll-password` |
| `exit_status: 3` mentioning ETag | The share did not return ETags for a listing; the poll cannot detect changes safely |
| `exit_status: 4` repeatedly | Something else keeps writing `index.json`; check Nextcloud's activity for `index.json` |
| Viewer never updates, no failures | Huginn not running, or the agent is disabled; run `rct-poll.sh` by hand |
