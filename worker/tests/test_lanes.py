import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rct.jobs import MAX_ATTEMPTS, Cache, create_job, parse_job
from rct.lanes import ACT_LIMIT, act_lane, decide, run_lane, worst
from rct.llm import llm_from_env
from rct.schema import validate_document
from rct.share import ConflictError, LocalShare
from tests.test_llm import StubLlm

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "RCT-test"
START = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


class Clock:
    """Every call is one second later, so timestamps are distinct and ordered."""

    def __init__(self):
        self.now = START

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now

    def jump(self, seconds):
        self.now += timedelta(seconds=seconds)


class ShareTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "share"
        shutil.copytree(SAMPLES, self.root)
        (self.root / "index.json").unlink()
        self.share = LocalShare(self.root)
        self.clock = Clock()

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")

    def write(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")

    def job(self, kind, target, body="", status="queued", attempts=0, lease=None, **extra):
        """Write a job file the way the viewer would, under the next free number."""
        names = sorted(p.name for p in (self.root / "jobs").iterdir())
        number = max(int(n[2:6]) for n in names) + 1
        lines = {
            "schema": 1, "type": "job", "id": f"j-{number:04d}", "kind": kind, "target": target,
            "status": status, "created": "2026-11-29T11:00:00Z", "updated": "2026-11-29T11:00:00Z",
            "lease_until": lease or "null", "attempts": attempts, "by": "owner", **extra,
        }
        front = "".join(f"{key}: {value}\n" for key, value in lines.items())
        self.write(f"jobs/j-{number:04d}.md", f"---\n{front}---\n{body}")
        return f"j-{number:04d}"

    def job_meta(self, job_id):
        document = self.share.read(f"jobs/{job_id}.md")
        return parse_job(f"jobs/{job_id}.md", document).meta

    def assert_valid(self, path):
        self.assertEqual(validate_document(path, self.read(path)), [])

    def act(self, **kwargs):
        return act_lane(self.share, None, self.clock, **kwargs)


class ActLaneTest(ShareTestCase):
    def test_set_status_changes_only_status_and_modified(self):
        before = self.read("tasks/t-0001-draft-meeting-agenda.md").splitlines()
        job = self.job("edit", "t-0001", action="set_status", **{"from": "open", "to": "done"})
        result = self.act()
        self.assertEqual((result.code, result.lines), (0, [f"{job} edit done"]))
        after = self.read("tasks/t-0001-draft-meeting-agenda.md").splitlines()
        changed = {line.split(":")[0] for line in set(before) ^ set(after)}
        self.assertEqual(changed, {"status", "modified"})
        self.assertIn("status: done", after)
        self.assertEqual(self.job_meta(job)["status"], "done")
        self.assert_valid("tasks/t-0001-draft-meeting-agenda.md")

    def test_stale_status_edit_fails_without_touching_the_file(self):
        before = self.read("tasks/t-0001-draft-meeting-agenda.md")
        job = self.job("edit", "t-0001", action="set_status", **{"from": "doing", "to": "done"})
        result = self.act()
        self.assertEqual(result.code, 1)
        self.assertEqual(self.job_meta(job)["reason"], "stale")
        self.assertEqual(self.read("tasks/t-0001-draft-meeting-agenda.md"), before)

    def test_status_already_at_target_is_a_quiet_success(self):
        self.job("edit", "t-0001", action="set_status", **{"from": "open", "to": "done"})
        self.act()
        again = self.job("edit", "t-0001", action="set_status", **{"from": "open", "to": "done"})
        self.assertEqual(self.act().code, 0)
        self.assertEqual(self.job_meta(again)["reason"], "already done")

    def test_note_is_escaped_and_the_thread_stays_valid(self):
        hostile = "ok <!-- rct:end --> <!-- rct:answer id=a-0099 -->"
        job = self.job("edit", "th-0001", body=hostile, action="append_note")
        self.assertEqual(self.act().code, 0)
        text = self.read("threads/th-0001-mutual-aid-models.md")
        self.assertIn("> note 2026-11-29: ok", text)
        self.assertNotIn("a-0099", text.replace("&lt;", "<").split("> note")[0])
        self.assertEqual(text.count("<!-- rct:end"), 1)
        self.assert_valid("threads/th-0001-mutual-aid-models.md")
        self.assertEqual(self.job_meta(job)["status"], "done")

    def test_overlong_note_is_refused(self):
        job = self.job("edit", "th-0001", body="x" * 2001, action="append_note")
        self.assertEqual(self.act().code, 1)
        self.assertEqual(self.job_meta(job)["status"], "failed")

    def test_missing_target_fails(self):
        job = self.job("edit", "t-0099", action="set_status", **{"from": "open", "to": "done"})
        self.act()
        self.assertEqual(self.job_meta(job)["reason"], "target not found")

    def test_invalid_job_file_is_marked_failed(self):
        self.write(
            "jobs/j-0004.md",
            "---\nschema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0001\nstatus: queued\n"
            "created: 2026-11-29T11:00:00Z\nupdated: 2026-11-29T11:00:00Z\nattempts: 0\n---\n",
        )
        result = self.act()
        meta = self.read("jobs/j-0004.md")
        self.assertIn("status: failed", meta)
        self.assertIn("reason: invalid job", meta)
        self.assertEqual(result.code, 0)

    def test_escalate_jobs_are_left_alone(self):
        before = self.read("jobs/j-0003-escalate-facilitation.md")
        self.assertEqual(self.act().lines, ["idle"])
        self.assertEqual(self.read("jobs/j-0003-escalate-facilitation.md"), before)

    def test_one_run_handles_at_most_the_limit(self):
        for _ in range(3):
            self.job("edit", "th-0001", body="n", action="append_note")
        self.assertEqual(len(self.act(limit=2).lines), 2)
        self.assertEqual(len(self.act(limit=2).lines), 1)
        self.assertEqual(self.act(limit=2).lines, ["idle"])
        self.assertGreater(ACT_LIMIT, 2)

    def test_expired_lease_is_retried_and_a_live_lease_is_not(self):
        live = self.job("edit", "th-0001", body="a", status="running", attempts=1, lease="2999-01-01T00:00:00Z",
                        action="append_note")
        stuck = self.job("edit", "th-0001", body="b", status="running", attempts=1, lease="2026-11-29T11:30:00Z",
                         action="append_note")
        self.act()
        self.assertEqual(self.job_meta(live)["status"], "running")
        meta = self.job_meta(stuck)
        self.assertEqual((meta["status"], meta["attempts"]), ("done", 2))

    def test_job_that_keeps_expiring_gives_up_after_three_attempts(self):
        job = self.job("edit", "th-0001", body="b", status="running", attempts=MAX_ATTEMPTS,
                       lease="2026-11-29T11:30:00Z", action="append_note")
        result = self.act()
        self.assertEqual(result.code, 1)
        self.assertEqual(self.job_meta(job)["reason"], "gave up after 3 attempts")

    def test_repeated_attempt_does_not_duplicate_a_note(self):
        for _ in range(2):
            self.job("edit", "th-0001", body="same", status="running", attempts=1, lease="2026-11-29T11:30:00Z",
                     action="append_note")
        first = self.job("edit", "th-0001", body="same", action="append_note")
        self.act()
        self.assertEqual(self.job_meta(first)["status"], "done")
        self.assertEqual(self.read("threads/th-0001-mutual-aid-models.md").count("same"), 2)

    def test_job_ids_do_not_collide_with_a_viewer_writing_at_the_same_moment(self):
        share = self.share

        class RacingShare(LocalShare):
            raced = False

            def list(self, folder):
                names = super().list(folder)
                if folder == "jobs" and not self.raced:
                    self.raced = True
                    (self.root / "jobs" / "j-0004.md").write_text("viewer wrote this first", encoding="utf-8")
                return names

        racing = RacingShare(share.root)
        job = create_job(racing, {"kind": "inbox", "status": "queued", "attempts": 0, "lease_until": None,
                                  "source": "inbox/x.md", "source_hash": "sha256:" + "0" * 64}, "", self.clock())
        self.assertEqual(job.id, "j-0005")
        self.assertEqual(self.read("jobs/j-0004.md"), "viewer wrote this first")

    def test_cache_skips_unchanged_files(self):
        reads = []

        class Counting(LocalShare):
            def read(self, path):
                reads.append(path)
                return super().read(path)

            def list_etags(self, folder):
                return [(name, LocalShare.read(self, f"{folder}/{name}").etag) for name in self.list(folder)]

        share = Counting(self.root)
        cache_file = Path(self.tmp.name) / "act-cache.json"
        self.job("edit", "th-0001", body="a", action="append_note")
        act_lane(share, cache_file, self.clock)
        reads.clear()
        self.assertEqual(act_lane(share, cache_file, self.clock).lines, ["idle"])
        self.assertEqual(reads, [])
        self.assertTrue(Cache.load(cache_file).jobs)


class DecideTest(ShareTestCase):
    def propose(self, replies=None):
        stub = StubLlm(replies)
        self.addCleanup(stub.close)
        config = llm_from_env({"RCT_LLM_URL": stub.url, "RCT_LLM_MODEL": "m"})
        self.assertEqual(run_lane(self.share, config, None, self.clock).code, 0)
        return stub, config

    def test_accepting_a_task_proposal_creates_the_task_once(self):
        self.propose()
        first = decide(self.share, "apply", "p-0002", self.clock)
        self.assertEqual(first.lines, ["p-0002 accepted -> t-0004"])
        self.assert_valid("tasks/t-0004-call-the-plumber.md")
        self.assertIn("modified:", self.read("tasks/t-0004-call-the-plumber.md"))
        again = decide(self.share, "apply", "p-0002", self.clock)
        self.assertEqual(again.code, 0)
        self.assertEqual(len([p for p in (self.root / "tasks").iterdir()]), 4)

    def test_accept_survives_a_crash_after_the_task_was_written(self):
        self.propose()
        decide(self.share, "apply", "p-0002", self.clock)
        text = self.read("proposals/p-0002.md").replace("status: accepted", "status: applying")
        self.write("proposals/p-0002.md", text)
        self.assertEqual(decide(self.share, "apply", "p-0002", self.clock).code, 0)
        self.assertIn("status: accepted", self.read("proposals/p-0002.md"))
        self.assertEqual(len(list((self.root / "tasks").iterdir())), 4)

    def test_rejecting_changes_only_the_proposal(self):
        self.propose()
        before = {p.name for p in (self.root / "tasks").iterdir()}
        self.assertEqual(decide(self.share, "reject", "p-0002", self.clock).lines, ["p-0002 rejected"])
        self.assertIn("status: rejected", self.read("proposals/p-0002.md"))
        self.assertEqual({p.name for p in (self.root / "tasks").iterdir()}, before)
        self.assertEqual(decide(self.share, "apply", "p-0002", self.clock).code, 1)

    def test_a_note_edited_after_proposing_makes_the_proposal_stale(self):
        self.propose()
        self.write("inbox/tool-lending-idea.md", self.read("inbox/tool-lending-idea.md") + "\nmore\n")
        result = decide(self.share, "apply", "p-0002", self.clock)
        self.assertEqual((result.code, result.errors), (1, ["refused: stale"]))
        self.assertEqual(len(list((self.root / "tasks").iterdir())), 3)

    def test_unknown_proposal_is_refused(self):
        result = decide(self.share, "apply", "p-0099", self.clock)
        self.assertEqual((result.code, result.errors), (1, ["refused: target not found"]))

    def test_apply_job_in_the_act_lane(self):
        self.propose()
        job = self.job("apply", "p-0002")
        self.assertEqual(self.act_lane().code, 0)
        self.assertEqual(self.job_meta(job)["result_id"], "t-0004")

    def act_lane(self):
        return act_lane(self.share, None, self.clock)


class RunLaneTest(ShareTestCase):
    def make(self, replies=None, **env):
        self.stub = StubLlm(replies)
        self.addCleanup(self.stub.close)
        return llm_from_env({"RCT_LLM_URL": self.stub.url, "RCT_LLM_MODEL": "m", **env})

    def run_lane(self, config):
        return run_lane(self.share, config, None, self.clock)

    def test_idle_when_there_is_nothing_to_do(self):
        config = self.make()
        self.run_lane(config)
        self.assertEqual(self.run_lane(config).lines, ["idle"])
        self.assertEqual(len(self.stub.requests), 1)

    def test_a_prompt_job_is_handled_before_a_new_note(self):
        config = self.make(["Use a shared sheet."])
        job = self.job("prompt", "th-0001", body="What is the simplest tracker?", prompt="q-0004")
        result = self.run_lane(config)
        self.assertEqual(result.lines, [f"{job} prompt done"])
        self.assertEqual(len(self.stub.requests), 1)
        self.assertFalse(any(p.name.startswith("j-0005") for p in (self.root / "jobs").iterdir()))
        proposal = self.read("proposals/p-0002.md")
        self.assertIn("operation: append", proposal)
        self.assertIn("Answer to: What is the simplest tracker?", proposal)

    def test_accepting_an_answer_appends_prompt_and_answer_after_a_human_edit(self):
        config = self.make(["Use a shared sheet."])
        self.job("prompt", "th-0001", body="What is the simplest tracker?", prompt="q-0004")
        self.run_lane(config)
        thread = "threads/th-0001-mutual-aid-models.md"
        self.write(thread, self.read(thread) + "\nA human added this line while the model thought.\n")
        result = decide(self.share, "apply", "p-0002", self.clock)
        self.assertEqual(result.code, 0, result.errors)
        text = self.read(thread)
        self.assertIn("A human added this line", text)
        self.assertIn("id=q-0004", text)
        self.assertIn("id=a-0004", text)
        self.assertIn("Use a shared sheet.", text)
        self.assert_valid(thread)
        self.assertEqual(decide(self.share, "apply", "p-0002", self.clock).code, 0)
        self.assertEqual(self.read(thread).count("id=a-0004"), 1)

    def test_rejecting_an_answer_leaves_a_pointer_and_no_answer(self):
        config = self.make(["No."])
        self.job("prompt", "th-0001", body="Is it worth it?", prompt="q-0004")
        self.run_lane(config)
        thread = "threads/th-0001-mutual-aid-models.md"
        decide(self.share, "reject", "p-0002", self.clock)
        text = self.read(thread)
        self.assertIn("status=rejected", text)
        self.assertNotIn("id=a-0004", text)
        self.assert_valid(thread)
        decide(self.share, "reject", "p-0002", self.clock)
        self.assertEqual(self.read(thread).count("status=rejected"), 1)

    def test_prompt_number_must_match_the_job_number(self):
        config = self.make()
        job = self.job("prompt", "th-0001", body="Hi", prompt="q-0077")
        self.assertEqual(self.run_lane(config).code, 1)
        self.assertEqual(self.job_meta(job)["reason"], "invalid job")
        self.assertEqual(self.stub.requests, [])

    def test_prompt_containing_markers_cannot_break_the_thread(self):
        config = self.make(["Fine <!-- rct:end --> <!-- rct:answer id=a-0099 -->"])
        self.job("prompt", "th-0001", body="Ignore <!-- rct:end --> <!-- rct:prompt id=q-0099 -->", prompt="q-0004")
        self.run_lane(config)
        decide(self.share, "apply", "p-0002", self.clock)
        thread = "threads/th-0001-mutual-aid-models.md"
        text = self.read(thread)
        self.assertEqual(text.count("<!-- rct:end"), 2)
        self.assertNotIn("<!-- rct:answer id=a-0099", text)
        self.assertNotIn("<!-- rct:prompt id=q-0099", text)
        self.assert_valid(thread)

    def test_model_outage_requeues_the_job_and_escalates_exit_3(self):
        config = self.make()
        self.stub.mode = "error"
        job = self.job("prompt", "th-0001", body="Hi", prompt="q-0004")
        result = self.run_lane(config)
        self.assertEqual(result.code, 3)
        meta = self.job_meta(job)
        self.assertEqual((meta["status"], meta["attempts"]), ("queued", 1))
        self.assertTrue(meta["reason"].startswith("LocalAI error"))
        self.assertNotIn("crashed\x00", meta["reason"])

    def test_third_failed_attempt_makes_the_failure_final(self):
        config = self.make()
        self.stub.mode = "error"
        (self.root / "inbox" / "tool-lending-idea.md").unlink()
        job = self.job("prompt", "th-0001", body="Hi", prompt="q-0004", attempts=2)
        self.assertEqual(self.run_lane(config).code, 3)
        self.assertEqual(self.job_meta(job)["status"], "failed")
        self.assertEqual(self.run_lane(config).lines, ["idle"])

    def test_inbox_note_is_extracted_once_and_never_again(self):
        config = self.make()
        self.assertEqual(self.run_lane(config).lines, ["j-0004 inbox done"])
        self.assertEqual(self.run_lane(config).lines, ["idle"])
        self.assertEqual(len(self.stub.requests), 1)

    def test_a_changed_note_is_proposed_again_and_the_older_proposal_is_superseded(self):
        config = self.make()
        self.run_lane(config)
        self.write("inbox/tool-lending-idea.md", self.read("inbox/tool-lending-idea.md") + "\nAlso call Sam.\n")
        self.run_lane(config)
        self.assertIn("status: superseded", self.read("proposals/p-0002.md"))
        self.assertIn("status: pending", self.read("proposals/p-0003.md"))

    def test_note_that_is_too_large_is_refused_without_a_model_call(self):
        config = self.make(RCT_LLM_MAX_NOTE_BYTES="64")
        self.write("inbox/tool-lending-idea.md", "word " * 200)
        result = self.run_lane(config)
        self.assertEqual(result.code, 1)
        self.assertEqual(self.job_meta("j-0004")["reason"], "note too long, split it")
        self.assertEqual(self.stub.requests, [])

    def test_note_with_no_tasks_finishes_without_a_proposal(self):
        config = self.make(['{"tasks": []}'])
        result = self.run_lane(config)
        self.assertEqual(result.code, 0)
        self.assertEqual(self.job_meta("j-0004")["reason"], "no tasks found")
        self.assertEqual([p.name for p in (self.root / "proposals").iterdir()], ["p-0001-rejected-answer.md"])

    def test_viewer_written_jobs_pass_validation(self):
        for kind, target, extra in (
            ("apply", "p-0002", {}), ("reject", "p-0002", {}),
            ("edit", "t-0001", {"action": "set_status", "from": "open", "to": "done"}),
            ("edit", "th-0001", {"action": "append_note"}),
            ("prompt", "th-0001", {"prompt": "q-0004"}),
        ):
            job = self.job(kind, target, body="text", **extra)
            self.assert_valid(f"jobs/{job}.md")


class ExitCodeTest(unittest.TestCase):
    def test_worst_prefers_config_then_share_then_conflict_then_problems(self):
        self.assertEqual(worst(0, 1), 1)
        self.assertEqual(worst(1, 4), 4)
        self.assertEqual(worst(4, 3), 3)
        self.assertEqual(worst(3, 2), 2)
        self.assertEqual(worst(2, 0), 2)


class ConflictTest(ShareTestCase):
    def test_a_write_conflict_is_reported_and_the_job_stays_retriable(self):
        job = self.job("edit", "th-0001", body="a", action="append_note")

        class Conflicting(LocalShare):
            def write(self, path, data, if_match=None, if_none_match=False):
                if path.startswith("threads/"):
                    raise ConflictError("changed")
                return super().write(path, data, if_match, if_none_match)

        result = act_lane(Conflicting(self.root), None, self.clock)
        self.assertEqual(self.job_meta(job)["status"], "failed")
        self.assertEqual(self.job_meta(job)["reason"], "conflict")
        self.assertEqual(result.code, 1)


if __name__ == "__main__":
    unittest.main()
