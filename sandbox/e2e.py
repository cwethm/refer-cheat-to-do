#!/usr/bin/env python3
"""End-to-end scenarios for the throwaway Nextcloud + Huginn + worker stack (slice S1).

    e2e.py setup            create the bot account, install the worker config, import the Huginn agents
    e2e.py test [NAME ...]  run the scenarios (all by default); exit 1 if any fails
    e2e.py list             print the scenario names

Standard library only. Every worker command runs inside the huginn-threaded container, the way Huginn
runs it on the real host; this script plays the owner (human edits, viewer-style job files) from outside.
See README.md and docs/slices/sandbox-1-docker-e2e.md.
"""

import base64
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLES = HERE.parent / "samples" / "RCT-test"
NC_PORT = int(os.environ.get("SANDBOX_NEXTCLOUD_PORT", "18080"))
LLM_PORT = int(os.environ.get("SANDBOX_LLM_PORT", "18089"))
MAIL_PORT = int(os.environ.get("SANDBOX_MAIL_PORT", "18025"))
BOT = "bot-in-space"
BOT_PASSWORD = "BotPass-sandbox-1"  # login password, used only by this script; the worker uses an app password
ROOT = "BotShare/RCT-test"
DAV = f"http://127.0.0.1:{NC_PORT}/remote.php/dav/files/{BOT}"
UA = "rct-sandbox-harness"
WORKER = "huginn-threaded"
FOLDERS = sorted(p.name for p in SAMPLES.iterdir() if p.is_dir())
DB_PASSWORD = "sandbox-db-password"

SCENARIOS = {}
STATE = {"env_dirty": False}


def scenario(function):
    SCENARIOS[function.__name__.replace("_", "-")] = function
    return function


# ---------------------------------------------------------------------------------------- assertions


class Run:
    """The result of one command inside a container."""

    def __init__(self, proc):
        self.code = proc.returncode
        self.out = proc.stdout.strip()
        self.err = proc.stderr.strip()

    def __str__(self):
        return f"exit {self.code}; stdout: {self.out[-600:]!r}; stderr: {self.err[-600:]!r}"


def check(condition, message):
    if not condition:
        raise AssertionError(str(message))


def same(actual, expected, what):
    if actual != expected:
        raise AssertionError(f"{what}: expected {expected!r}, got {actual!r}")


def exits(run, code):
    if run.code != code:
        raise AssertionError(f"expected exit {code}: {run}")
    return run


# ------------------------------------------------------------------------------------------ docker


def compose(*args, stdin=None, timeout=900):
    return subprocess.run(
        ["docker", "compose", *args], cwd=HERE, input=stdin, text=True, capture_output=True, timeout=timeout
    )


def run_in(service, argv, user=None, env=None, stdin=None, timeout=900):
    command = ["exec", "-T"]
    if user:
        command += ["-u", user]
    for key, value in (env or {}).items():
        command += ["-e", f"{key}={value}"]
    return Run(compose(*command, service, *argv, stdin=stdin, timeout=timeout))


def worker(name, *args):
    """One of the wrapper scripts, exactly as Huginn's Shell Command agent runs it."""
    return run_in(WORKER, [f"/opt/rct/worker/bin/rct-{name}.sh", *args])


def py(code):
    """Run Python inside the worker container with the worker's venv, code and settings."""
    shell = "set -a; . /etc/rct/env; set +a; cd /opt/rct/worker && exec /opt/rct/venv/bin/python -"
    return run_in(WORKER, ["bash", "-c", shell], stdin=code)


def sql(statement):
    proc = run_in("db", ["mysql", f"-uroot", f"-p{DB_PASSWORD}", "huginn", "-N", "-B", "-e", statement])
    check(proc.code == 0, f"sql failed: {proc}")
    return proc.out


def huginn(ruby):
    """Run Ruby inside Huginn's Rails app; the script prints one 'RESULT:<json>' line."""
    run = run_in(WORKER, ["bash", "-c", "cd /app && RAILS_ENV=production exec bundle exec rails runner -"], stdin=ruby)
    for line in run.out.splitlines():
        if line.startswith("RESULT:"):
            return json.loads(line[len("RESULT:"):])
    raise AssertionError(f"the Huginn script gave no result: {run}")


def set_command(name, command):
    """Point a Shell Command agent at another command; returns the command it had."""
    return huginn(
        f'agent = User.find_by!(username: "admin").agents.find_by!(name: {json.dumps(name)})\n'
        'previous = agent.options["command"]\n'
        f'agent.update!(options: agent.options.merge("command" => {json.dumps(command)}))\n'
        'puts "RESULT:" + previous.to_json\n'
    )


def read_password():
    return run_in(WORKER, ["cat", "/etc/rct/poll-password"]).out + "\n"


def write_password(text):
    exits(run_in(WORKER, ["bash", "-c", "cat > /etc/rct/poll-password"], stdin=text), 0)


def set_env(**values):
    """Add or override settings in /etc/rct/env (as root, like the host owner would)."""
    lines = "".join(f"{key}={value}\n" for key, value in values.items())
    exits(run_in(WORKER, ["bash", "-c", "cat /etc/rct/env.orig - > /etc/rct/env"], user="root", stdin=lines), 0)
    STATE["env_dirty"] = True


def restore_env():
    exits(run_in(WORKER, ["cp", "/etc/rct/env.orig", "/etc/rct/env"], user="root"), 0)
    STATE["env_dirty"] = False


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def worker_requests(since):
    """HTTP methods the worker (not this script) sent to Nextcloud's WebDAV since a timestamp."""
    log = compose("logs", "--no-log-prefix", "--since", since, "nextcloud").stdout
    methods = []
    for line in log.splitlines():
        match = re.search(r'"([A-Z]+) /remote\.php/dav/files/' + BOT, line)
        if match and UA not in line:
            methods.append(match.group(1))
    return methods


# ------------------------------------------------------------------------------------------ nextcloud


def dav(method, path, data=None, headers=None):
    """A WebDAV request as the bot account; returns (status, headers, body). Never raises on HTTP errors."""
    request = urllib.request.Request(f"{DAV}/{urllib.parse.quote(path)}", data=data, method=method)
    request.add_header("Authorization", "Basic " + base64.b64encode(f"{BOT}:{BOT_PASSWORD}".encode()).decode())
    request.add_header("User-Agent", UA)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def share_path(relative):
    return f"{ROOT}/{relative}" if relative else ROOT


def fetch(relative):
    """(text, etag) of a share file, or (None, None) when it does not exist."""
    status, headers, body = dav("GET", share_path(relative))
    if status == 404:
        return None, None
    check(status == 200, f"GET {relative}: {status}")
    return body.decode("utf-8"), headers.get("ETag")


def get(relative):
    return fetch(relative)[0]


def put(relative, text, if_match=None, new=False):
    headers = {"Content-Type": "text/markdown; charset=utf-8"}
    if if_match:
        headers["If-Match"] = if_match
    if new:
        headers["If-None-Match"] = "*"
    status, response, _ = dav("PUT", share_path(relative), text.encode("utf-8"), headers)
    return status, response.get("ETag")


def etags(folder):
    """{file name: ETag} for the files directly inside a share folder ('' is the share root)."""
    status, _, body = dav("PROPFIND", share_path(folder) + "/", None, {"Depth": "1"})
    if status == 404:
        return {}
    check(status == 207, f"PROPFIND {folder}: {status}")
    found = {}
    for response in ET.fromstring(body).iter("{DAV:}response"):
        if response.find(".//{DAV:}collection") is not None:
            continue
        name = urllib.parse.unquote(response.findtext("{DAV:}href").rstrip("/").rsplit("/", 1)[-1])
        found[name] = response.findtext(".//{DAV:}getetag")
    return found


def snapshot():
    return {folder: etags(folder) for folder in ("", *FOLDERS)}


def edit_by_hand(relative, change):
    """A person edits a share file in Nextcloud: read, change the text, write back only if unchanged."""
    text, etag = fetch(relative)
    check(text is not None, f"{relative} does not exist")
    status, _ = put(relative, change(text), if_match=etag)
    check(status in (200, 204), f"human edit of {relative} failed: {status}")


def seed():
    """Reset the share to the sample records (without index.json), the worker's state and the stubs."""
    if STATE["env_dirty"]:
        restore_env()
    dav("DELETE", ROOT)
    for folder in ("BotShare", ROOT, *(f"{ROOT}/{name}" for name in FOLDERS)):
        dav("MKCOL", folder)
    for path in sorted(SAMPLES.rglob("*.md")):
        relative = path.relative_to(SAMPLES).as_posix()
        status, _ = put(relative, path.read_text(encoding="utf-8"), new=True)
        check(status == 201, f"seeding {relative}: {status}")
    exits(run_in(WORKER, ["bash", "-c", "rm -f /var/lib/rct/*"]), 0)
    llm("POST", "/_reset")
    mail("DELETE", "/api/v1/messages")


def index():
    return json.loads(get("index.json"))


def by_id(entries, record_id):
    for entry in entries:
        if entry["id"] == record_id:
            return entry
    raise AssertionError(f"{record_id} is not in the index")


def new_job(kind, target, body="", **extra):
    """Write a job file the way the viewer does (byte-for-byte what ShareJobService::render produces)."""
    number = max(int(name[2:6]) for name in etags("jobs")) + 1
    job_id = f"j-{number:04d}"
    now = utc_stamp()
    fields = {"schema": 1, "type": "job", "id": job_id, "kind": kind, "target": target}
    fields.update(extra)
    if kind == "prompt":
        fields["prompt"] = f"q-{number:04d}"
    fields.update({"status": "queued", "created": now, "updated": now, "lease_until": "null", "attempts": 0, "by": "owner"})
    front = "".join(f"{key}: {value}\n" for key, value in fields.items())
    status, _ = put(f"jobs/{job_id}.md", f"---\n{front}---\n{body}", new=True)
    check(status == 201, f"creating {job_id}: {status}")
    return job_id


# ---------------------------------------------------------------------------------------------- stubs


def http_json(url, method="GET", payload=None):
    data = json.dumps(payload if payload is not None else {}).encode() if method != "GET" else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    try:
        return json.loads(body)
    except ValueError:
        return body.decode("utf-8", "replace")


def llm(method, path, payload=None):
    return http_json(f"http://127.0.0.1:{LLM_PORT}{path}", method, payload)


def mail(method, path):
    return http_json(f"http://127.0.0.1:{MAIL_PORT}{path}", method)


def script(*replies):
    """Queue canned model replies: a string, or a dict with content, status and delay (seconds)."""
    llm("POST", "/_script", {"replies": [r if isinstance(r, dict) else {"content": r} for r in replies]})


def tasks_reply(*titles):
    return json.dumps({"tasks": [{"title": title, "due": None, "tags": []} for title in titles]})


# ------------------------------------------------------------------------------------------- huginn


def run_agents(*names, digest=False):
    """Run Huginn agents once each (as the scheduler would), propagate events, optionally flush the digest.

    Events travel two hops (shell agent -> failure trigger -> digest), and each hop is one
    Agent.receive! pass. The harness does both itself so it never depends on Huginn's own
    once-a-minute propagation landing in time.

    Returns {"runs": [{"name", "events": [payload]}], "failures": [new payloads of the failure trigger]}.
    """
    ruby = f"""
user = User.find_by!(username: "admin")
trigger = user.agents.find_by!(name: "RCT worker failed")
seen = trigger.events.maximum(:id).to_i
out = {{"runs" => []}}
# Event propagation and the digest's mail go through Huginn's job queue; wait until it is idle.
drain = lambda do
  deadline = Time.now + 60
  sleep 1 while Time.now < deadline && Delayed::Job.where(failed_at: nil).where("run_at <= ?", Time.now).exists?
end
{json.dumps(list(names))}.each do |name|
  agent = user.agents.find_by!(name: name)
  before = agent.events.maximum(:id).to_i
  agent.check
  out["runs"] << {{"name" => name, "events" => agent.events.where("id > ?", before).order(:id).map(&:payload)}}
end
Agent.receive!
drain.call
{'Agent.receive!; drain.call; user.agents.find_by!(name: "RCT failure digest").check; drain.call' if digest else ''}
out["failures"] = trigger.events.where("id > ?", seen).order(:id).map(&:payload)
puts "RESULT:" + out.to_json
"""
    return huginn(ruby)


def only_event(result, name):
    for run in result["runs"]:
        if run["name"] == name:
            check(len(run["events"]) == 1, f"{name} should make one event, made {run['events']}")
            return run["events"][0]
    raise AssertionError(f"{name} did not run")


def wait_for(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = condition()
        if found:
            return found
        time.sleep(2)
    raise AssertionError(f"timed out after {seconds}s waiting for {what}")


# ----------------------------------------------------------------------------------------- scenarios

CONTRACT = r"""
import json
import time
from rct.share import ConflictError, share_from_env

share = share_from_env()
seen = {}


def listed():
    return dict(share.list_etags("scratch")).get("a.md")


# Nextcloud keeps a file's ETag when it is rewritten within the same second, so every step waits.
first = share.write("scratch/a.md", b"one\n", if_none_match=True)
time.sleep(1.2)
seen["create_returns_listing_etag"] = bool(first) and first == listed()
try:
    share.write("scratch/a.md", b"clobber\n", if_none_match=True)
    seen["create_over_existing"] = "allowed"
except ConflictError:
    seen["create_over_existing"] = "refused"
second = share.write("scratch/a.md", b"two\n", if_match=first)
time.sleep(1.2)
seen["update_returns_listing_etag"] = bool(second) and second == listed() and second != first
try:
    share.write("scratch/a.md", b"stale\n", if_match=first)
    seen["stale_update"] = "allowed"
except ConflictError:
    seen["stale_update"] = "refused"
seen["content_kept"] = share.read("scratch/a.md").data == b"two\n"
print(json.dumps(seen))
"""


@scenario
def nextcloud_contract():
    """ETags, If-None-Match and If-Match on real Nextcloud, through the worker's own WebDAV client."""
    seed()
    dav("MKCOL", share_path("scratch"))
    try:
        seen = json.loads(exits(py(CONTRACT), 0).out)
    finally:
        dav("DELETE", share_path("scratch"))
    same(
        seen,
        {
            "create_returns_listing_etag": True,
            "create_over_existing": "refused",
            "update_returns_listing_etag": True,
            "stale_update": "refused",
            "content_kept": True,
        },
        "Nextcloud's conditional writes",
    )


@scenario
def poll_cycle():
    """Index on first poll, 'unchanged' (listing only, no file bodies) afterwards, reindex after a human edit."""
    seed()
    first = exits(worker("poll"), 0)
    check("indexed 8 record(s), 0 problem(s)" in first.out, first)
    built = index()
    same([len(built[key]) for key in ("tasks", "threads", "jobs", "proposals", "problems")], [3, 2, 2, 1, 0], "index counts")
    time.sleep(1.5)
    mark = utc_stamp()
    same(exits(worker("poll"), 0).out, "unchanged", "second poll")
    methods = worker_requests(mark)
    check(methods and set(methods) == {"PROPFIND"}, f"an unchanged poll must only list, but sent {methods}")
    edit_by_hand("tasks/t-0001-draft-meeting-agenda.md", lambda text: text.replace("status: open", "status: doing", 1))
    check("indexed" in exits(worker("poll"), 0).out, "a human edit must trigger a reindex")
    same(by_id(index()["tasks"], "t-0001")["status"], "doing", "reindexed status")
    same(exits(worker("poll"), 0).out, "unchanged", "poll after the reindex")


@scenario
def wrong_password():
    """A refused login is exit 3 and the share is not touched; the next good run recovers."""
    seed()
    exits(worker("poll"), 0)
    before = snapshot()
    saved = read_password()
    try:
        write_password("not-the-password\n")
        poll = exits(worker("poll"), 3)
        check("share error" in poll.err and "401" in poll.err, poll)
        exits(worker("act"), 3)
    finally:
        write_password(saved)
    same(snapshot(), before, "share contents after refused logins")
    exits(worker("poll"), 0)


HOOK = r"""
import sys
import time
from rct.share import WebDavShare
from rct.__main__ import main

real = WebDavShare.write
fired = []


def write(self, path, data, if_match=None, if_none_match=False):
    if path.startswith("jobs/") and if_match and not fired:
        fired.append(path)
        time.sleep(1.2)  # a later second, or Nextcloud keeps the old ETag
        current = self.read(path)
        real(self, path, current.data + b"\nEdited by hand while the worker was busy.\n")
    return real(self, path, data, if_match=if_match, if_none_match=if_none_match)


WebDavShare.write = write
sys.exit(main(["rct", "act", "--webdav"]))
"""


@scenario
def write_conflict():
    """A person edits a job file between the worker's read and write: exit 4, their edit survives, a rerun works."""
    seed()
    exits(worker("poll"), 0)
    task = "tasks/t-0001-draft-meeting-agenda.md"
    untouched = get(task)
    job = new_job("edit", "t-0001", action="set_status", **{"from": "open", "to": "done"})
    run = exits(py(HOOK), 4)
    check(f"conflict on {job}" in run.err, run)
    check("Edited by hand while the worker was busy." in get(f"jobs/{job}.md"), "the human edit was overwritten")
    same(get(task), untouched, "the task must not change when its job conflicted")
    exits(worker("act"), 0)
    check("status: done" in get(task), "the rerun should finish the job")


@scenario
def act_jobs():
    """Fast-lane jobs: set status touches only status and modified; notes are escaped; bad jobs fail visibly."""
    seed()
    exits(worker("poll"), 0)
    task = "tasks/t-0001-draft-meeting-agenda.md"
    thread = "threads/th-0002-meeting-facilitation.md"
    before = get(task)
    changes = new_job("edit", "t-0001", action="set_status", **{"from": "open", "to": "done"})
    note = new_job(
        "edit", "th-0002", "Ask the group about timing. <!-- rct:end id=a-9999 -->", action="append_note"
    )
    stale = new_job("edit", "t-0003", action="set_status", **{"from": "open", "to": "doing"})
    hostile = new_job("edit", "t-0002", action="delete_everything")
    run = exits(worker("act"), 1)
    for job in (changes, note):
        check(f"{job} edit done" in run.out, run)
    after = get(task)
    changed = {line.split(":")[0] for line in set(before.splitlines()) ^ set(after.splitlines())}
    same(changed, {"status", "modified"}, "lines changed by set_status")
    check("status: done" in after, after)
    text = get(thread)
    check("> note " in text and "Ask the group about timing." in text, "the note is missing")
    check("&lt;!-- rct:end id=a-9999" in text, "the note's markers must be escaped")
    same(text.count("<!-- rct:end"), 1, "markers in the thread (the original only)")
    built = index()
    same([p["path"] for p in built["problems"]], [f"jobs/{hostile}.md"], "index problems (only the invalid job)")
    marked = get(f"jobs/{hostile}.md")
    check("status: failed" in marked and "reason: invalid job" in marked, marked)
    same(by_id(built["jobs"], changes)["status"], "done", "set_status job")
    same(by_id(built["jobs"], stale)["reason"], "stale", "stale job")
    same(by_id(built["jobs"], "j-0003")["status"], "queued", "escalate jobs are left alone")
    same(by_id(built["tasks"], "t-0001")["status"], "done", "task in the index right after act")
    same(exits(worker("act"), 0).out.splitlines()[0], "idle", "second act")


@scenario
def prompt_and_answer():
    """Thread question -> model answer proposal -> accept (after a human edit) and reject paths."""
    seed()
    exits(worker("poll"), 0)
    thread = "threads/th-0001-mutual-aid-models.md"
    original = get(thread)
    script("Use a shared sheet.")
    job = new_job("prompt", "th-0001", "What is the simplest tracker?")
    run = exits(worker("run"), 0)
    check(f"{job} prompt done" in run.out, run)
    same(get(thread), original, "the thread before the answer is accepted")
    proposal = get("proposals/p-0002.md")
    for expected in ("status: pending", "operation: append", f"source_job: {job}", "Use a shared sheet."):
        check(expected in proposal, f"p-0002 lacks {expected!r}")
    (request,) = llm("GET", "/_requests")
    same(request["max_tokens"], 600, "answer token limit")
    check("What is the simplest tracker?" in json.dumps(request["messages"]), "the prompt was not sent")
    edit_by_hand(thread, lambda text: text + "\nA person added this while the model thought.\n")
    accept = new_job("apply", "p-0002")
    check(f"{accept} apply done" in exits(worker("act"), 0).out, "the apply job did not finish")
    text = get(thread)
    for expected in ("A person added this while the model thought.", "id=q-0004", "id=a-0004", "Use a shared sheet."):
        check(expected in text, f"the accepted thread lacks {expected!r}")
    built = index()
    same(built["problems"], [], "index problems after accepting")
    same(by_id(built["proposals"], "p-0002")["status"], "accepted", "proposal status")
    exits(worker("decide", "apply", "p-0002"), 0)
    same(get(thread).count("id=a-0004"), 1, "answers after a repeated accept")
    script("Not sure.")
    second = new_job("prompt", "th-0001", "Is it worth it?")
    exits(worker("run"), 0)
    new_job("reject", "p-0003")
    exits(worker("act"), 0)
    text = get(thread)
    check("status=rejected" in text and "Is it worth it?" in text, "the rejected question should leave a pointer")
    check("Not sure." not in text, "a rejected answer must not reach the thread")
    same(index()["problems"], [], "index problems after rejecting")
    same(by_id(index()["proposals"], "p-0003")["status"], "rejected", "proposal status")
    check(second.startswith("j-"), second)


def inbox_run(*replies):
    script(*replies)
    return worker("run")


@scenario
def extract_good():
    """Inbox note -> proposal (JSON mode requested) -> accept creates exactly one valid task."""
    seed()
    exits(worker("poll"), 0)
    run = exits(inbox_run(tasks_reply("Call the plumber")), 0)
    check("inbox done" in run.out, run)
    (request,) = llm("GET", "/_requests")
    same(request["response_format"], {"type": "json_object"}, "response_format sent to the model")
    proposal = by_id(index()["proposals"], "p-0002")
    same((proposal["status"], proposal["operation"]), ("pending", "create"), "proposal")
    same(len(etags("tasks")), 3, "tasks before accepting")
    same(exits(worker("decide", "apply", "p-0002"), 0).out.splitlines()[0], "p-0002 accepted -> t-0004", "accept")
    created = [name for name in etags("tasks") if name.startswith("t-0004")]
    same(len(created), 1, "the new task file")
    check("Source note: inbox/tool-lending-idea.md" in get(f"tasks/{created[0]}"), "the task should name its source note")
    exits(worker("decide", "apply", "p-0002"), 0)
    same(len(etags("tasks")), 4, "tasks after a repeated accept")
    same(index()["problems"], [], "index problems")
    same(exits(worker("run"), 0).out.splitlines()[0], "idle", "run after the note was handled")
    same(len(llm("GET", "/_requests")), 1, "model calls for one note")


@scenario
def extract_fenced_and_empty():
    """A reply wrapped in a code fence is accepted; a note with no tasks makes no proposal."""
    seed()
    exits(worker("poll"), 0)
    exits(inbox_run("```json\n" + tasks_reply("Call the plumber") + "\n```"), 0)
    same(by_id(index()["proposals"], "p-0002")["operation"], "create", "fenced reply")
    seed()
    exits(worker("poll"), 0)
    run = exits(inbox_run('{"tasks": []}'), 0)
    check("no tasks found" in run.out, run)
    same([p["id"] for p in index()["proposals"]], ["p-0001"], "proposals after an empty extraction")


@scenario
def extract_invalid_output():
    """An invalid reply gets one retry with the validator's complaint; two bad replies fail the job once."""
    seed()
    exits(worker("poll"), 0)
    exits(inbox_run("this is not json", tasks_reply("Call the plumber")), 0)
    first, second = llm("GET", "/_requests")
    check("invalid" in json.dumps(second["messages"][-1]), "the retry must quote the validator's complaint")
    same(by_id(index()["proposals"], "p-0002")["status"], "pending", "proposal after a retry")
    seed()
    exits(worker("poll"), 0)
    run = exits(inbox_run("nope", "still nope"), 1)
    check("invalid model output" in run.out, run)
    same(len(llm("GET", "/_requests")), 2, "model calls for an invalid note")
    same([p["id"] for p in index()["proposals"]], ["p-0001"], "proposals after two bad replies")
    same(exits(worker("run"), 0).out.splitlines()[0], "idle", "a failed note must not be retried forever")
    same(len(llm("GET", "/_requests")), 2, "model calls after the failure")


@scenario
def extract_model_trouble():
    """Model errors and timeouts are exit 3 with the job kept for a retry; no duplicate proposal results."""
    seed()
    exits(worker("poll"), 0)
    run = exits(inbox_run({"status": 500, "content": "model crashed"}), 3)
    check("LocalAI" in run.err, run)
    job = [j for j in index()["jobs"] if j["kind"] == "inbox"][0]
    same((job["status"], job["attempts"]), ("queued", 1), "job after a model error")
    exits(inbox_run(tasks_reply("Call the plumber")), 0)
    same(by_id(index()["jobs"], job["id"])["status"], "done", "job after the retry")
    same(len([p for p in index()["proposals"] if p["status"] == "pending"]), 1, "pending proposals")
    seed()
    exits(worker("poll"), 0)
    set_env(RCT_LLM_TIMEOUT=5)
    started = time.monotonic()
    run = exits(inbox_run({"content": tasks_reply("Call the plumber"), "delay": 9}), 3)
    check(time.monotonic() - started < 8, "a slow model must time out, not block")
    check("LocalAI" in run.err, run)
    restore_env()
    exits(inbox_run(tasks_reply("Call the plumber")), 0)
    same(len([p for p in index()["proposals"] if p["status"] == "pending"]), 1, "pending proposals after the timeout")


@scenario
def no_overlap():
    """A slow model run blocks only itself: a second run says busy, and the fast lane keeps working."""
    seed()
    exits(worker("poll"), 0)
    script({"content": tasks_reply("Call the plumber"), "delay": 9})
    holder = subprocess.Popen(
        ["docker", "compose", "exec", "-T", WORKER, "/opt/rct/worker/bin/rct-run.sh"],
        cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        time.sleep(4)
        job = new_job("edit", "t-0002", action="set_status", **{"from": "doing", "to": "done"})
        started = time.monotonic()
        act = exits(worker("act"), 0)
        elapsed = time.monotonic() - started
        check(f"{job} edit done" in act.out, act)
        check(elapsed < 8, f"the fast lane waited {elapsed:.1f}s for the model")
        same(exits(worker("run"), 0).out, "busy", "second run while the first is thinking")
    finally:
        out, err = holder.communicate(timeout=120)
    check(holder.returncode == 0 and "inbox done" in out, f"the slow run failed: {out!r} {err!r}")
    same(len(llm("GET", "/_requests")), 1, "model calls")


@scenario
def loop_protection():
    """Writes made by the lanes never make the next poll or run create jobs, proposals or model calls."""
    seed()
    exits(worker("poll"), 0)
    exits(inbox_run(tasks_reply("Call the plumber")), 0)
    exits(worker("act"), 0)
    settled = snapshot()
    for name in ("poll", "poll", "act", "run", "poll"):
        run = exits(worker(name), 0)
        check(run.out.splitlines()[0] in ("unchanged", "idle"), f"{name} should find nothing to do: {run}")
    same(snapshot(), settled, "share contents after idle runs")
    same(len(llm("GET", "/_requests")), 1, "model calls")


@scenario
def huginn_agents():
    """The imported agents run the wrappers; only exit codes 2-4 reach the failure trigger and the digest."""
    seed()
    script(tasks_reply("Call the plumber"))
    result = run_agents("RCT poll", "RCT act", "RCT run")
    poll = only_event(result, "RCT poll")
    same(poll["exit_status"], 0, "poll exit")
    check("indexed" in poll["output"], poll)
    same(only_event(result, "RCT act")["exit_status"], 0, "act exit")
    run = only_event(result, "RCT run")
    same(run["exit_status"], 0, "run exit")
    check("inbox done" in run["output"], run)
    same(result["failures"], [], "failures after healthy runs")

    put("tasks/t-0099-broken.md", "no front matter here\n", new=True)
    same(only_event(run_agents("RCT poll"), "RCT poll")["exit_status"], 1, "poll with a broken file")
    same(run_agents("RCT poll")["failures"], [], "failures after exit 1 (a problem the owner can see)")
    dav("DELETE", share_path("tasks/t-0099-broken.md"))

    saved = read_password()
    try:
        write_password("not-the-password\n")
        result = run_agents("RCT poll", "RCT act", digest=True)
    finally:
        write_password(saved)
    same([only_event(result, n)["exit_status"] for n in ("RCT poll", "RCT act")], [3, 3], "exits with a bad password")
    same(len(result["failures"]), 2, "failure events")
    check(all("exit 3" in f["message"] for f in result["failures"]), result["failures"])

    put("inbox/second-idea.md", "Idea: a shared ladder for the street.\n", new=True)
    script({"status": 500, "content": "model crashed"})
    result = run_agents("RCT run")
    same(only_event(result, "RCT run")["exit_status"], 3, "run exit with the model down")
    same(len(result["failures"]), 1, "failure events for the model being down")

    # A script Huginn cannot start (not pulled yet, wrong path) makes an event with a null exit_status.
    original = set_command("RCT act", "/opt/rct/worker/bin/rct-does-not-exist.sh")
    try:
        result = run_agents("RCT act")
    finally:
        set_command("RCT act", original)
    missing = only_event(result, "RCT act")
    same(missing["exit_status"], None, "exit status of a script that cannot start")
    check("No such file" in missing["errors"], missing)
    same(len(result["failures"]), 1, "failure events for a script that cannot start")
    check("did not start" in result["failures"][0]["message"], result["failures"])

    messages = wait_for(lambda: mail("GET", "/api/v1/messages")["messages"], 90, "the digest email")
    same(len(messages), 1, "digest emails")
    same(messages[0]["Subject"], "RCT worker: failures in the last hour", "digest subject")
    body = mail("GET", f"/api/v1/message/{messages[0]['ID']}")["Text"]
    check("exit 3" in body, body)


@scenario
def huginn_schedule():
    """Huginn's own scheduler runs the poll agent every minute, with nothing triggering it from outside."""
    seed()
    count = "SELECT COUNT(*) FROM events e JOIN agents a ON a.id = e.agent_id WHERE a.name = 'RCT poll'"
    before = int(sql(count))
    sql("UPDATE agents SET schedule = 'every_1m' WHERE name = 'RCT poll'")
    try:
        wait_for(lambda: int(sql(count)) > before, 150, "a scheduled poll event")
    finally:
        sql("UPDATE agents SET schedule = 'never' WHERE name = 'RCT poll'")
    payload = sql(
        "SELECT e.payload FROM events e JOIN agents a ON a.id = e.agent_id "
        "WHERE a.name = 'RCT poll' ORDER BY e.id DESC LIMIT 1"
    )
    check("indexed 8 record(s)" in payload, payload)
    check("index.json" not in payload and get("index.json") is not None, "the scheduled poll should have built the index")


# ------------------------------------------------------------------------------------------- setup

RESET_AGENTS = """
user = User.find_by!(username: "admin")
user.agents.destroy_all
data = JSON.parse(File.read("/tmp/rct-scenario.json"))
import = ScenarioImport.new(data: data.to_json)
import.set_user(user)
raise "scenario is invalid: #{import.errors.full_messages}" unless import.valid?
import.import
user.agents.update_all(schedule: "never")
puts "RESULT:" + {agents: user.agents.pluck(:name)}.to_json
"""


def setup():
    info = run_in("nextcloud", ["php", "occ", "user:info", BOT], user="www-data")
    if info.code != 0:
        added = run_in(
            "nextcloud", ["php", "occ", "user:add", "--password-from-env", BOT],
            user="www-data", env={"OC_PASS": BOT_PASSWORD},
        )
        exits(added, 0)
    token = run_in(
        "nextcloud", ["php", "occ", "user:auth-tokens:add", "--password-from-env", BOT],
        user="www-data", env={"OC_PASS": BOT_PASSWORD},
    )
    exits(token, 0)
    app_password = token.out.splitlines()[-1].strip()
    check(len(app_password) >= 20, f"unexpected token output: {token}")
    write_password(app_password + "\n")
    config = (HERE / "rct.env").read_text(encoding="utf-8")
    exits(
        run_in(
            WORKER, ["bash", "-c", "cat > /etc/rct/env && chmod 644 /etc/rct/env && cp -p /etc/rct/env /etc/rct/env.orig"],
            user="root", stdin=config,
        ),
        0,
    )
    exits(
        run_in(
            WORKER, ["bash", "-c", "cat > /tmp/rct-scenario.json && chmod 644 /tmp/rct-scenario.json"],
            user="root", stdin=(HERE / "scenario.json").read_text("utf-8"),
        ),
        0,
    )
    agents = huginn(RESET_AGENTS)["agents"]
    check("RCT poll" in agents and len(agents) == 5, agents)
    print(f"setup done: bot account, app password, worker config, {len(agents)} Huginn agents")


def main(argv):
    command = argv[1] if len(argv) > 1 else "test"
    if command == "setup":
        setup()
        return 0
    if command == "list":
        print("\n".join(SCENARIOS))
        return 0
    if command != "test":
        print(__doc__, file=sys.stderr)
        return 2
    names = argv[2:] or list(SCENARIOS)
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        print(f"unknown scenario(s): {', '.join(unknown)}; try './run.sh' with one of: {', '.join(SCENARIOS)}", file=sys.stderr)
        return 2
    failed = []
    for name in names:
        started = time.monotonic()
        try:
            SCENARIOS[name]()
        except Exception as error:
            failed.append(name)
            elapsed = time.monotonic() - started
            detail = str(error) if isinstance(error, AssertionError) else "".join(traceback.format_exception_only(type(error), error)).strip()
            print(f"FAIL {name} ({elapsed:.0f}s): {detail}")
            if not isinstance(error, AssertionError):
                traceback.print_exc()
        else:
            print(f"PASS {name} ({time.monotonic() - started:.0f}s)")
        sys.stdout.flush()
    if STATE["env_dirty"]:
        restore_env()
    print(f"{len(names) - len(failed)}/{len(names)} scenarios passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
