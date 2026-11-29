import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rct.__main__ import main
from rct.poll import state_lock
from tests.test_llm import StubLlm
from tests.test_webdav import PASSWORD, StubServer

BIN = Path(__file__).resolve().parents[1] / "bin"
EDIT_JOB = (
    "---\nschema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0001\naction: set_status\nfrom: open\nto: done\n"
    "status: queued\ncreated: 2026-11-29T11:00:00Z\nupdated: 2026-11-29T11:00:00Z\nlease_until: null\n"
    "attempts: 0\nby: owner\n---\n"
)


class LaneCliTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer()
        self.stub.load_samples()
        self.addCleanup(self.stub.close)
        self.llm = StubLlm()
        self.addCleanup(self.llm.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        (folder / "pw").write_text(PASSWORD + "\n", encoding="utf-8")
        os.chmod(folder / "pw", 0o600)
        self.state = folder / "state" / "poll.json"
        self.env = {
            "RCT_WEBDAV_URL": self.stub.url,
            "RCT_WEBDAV_USER": "bot",
            "RCT_WEBDAV_ROOT": "Root",
            "RCT_PASSWORD_FILE": str(folder / "pw"),
            "RCT_STATE_FILE": str(self.state),
            "RCT_LLM_URL": self.llm.url,
            "RCT_LLM_MODEL": "m",
        }

    def put(self, path, text):
        self.stub.files[path] = text.encode("utf-8")
        self.stub.versions[path] = self.stub.versions.get(path, 0) + 1

    def cli(self, *args, drop=()):
        env = {k: v for k, v in self.env.items() if k not in drop}
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, env), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["rct", *args])
        self.out, self.err = stdout.getvalue(), stderr.getvalue()
        return code

    def test_act_carries_out_a_job_then_reindexes_once(self):
        self.put("jobs/j-0004.md", EDIT_JOB)
        self.assertEqual(self.cli("act", "--webdav"), 0)
        self.assertIn("j-0004 edit done", self.out)
        self.assertIn("indexed", self.out)
        self.assertIn(b"status: done", self.stub.files["tasks/t-0001-draft-meeting-agenda.md"])
        index = json.loads(self.stub.files["index.json"])
        self.assertEqual({j["id"]: j["status"] for j in index["jobs"]}["j-0004"], "done")
        self.assertNotIn(PASSWORD, self.out + self.err)

    def test_a_lane_that_changed_something_reindexes_even_when_the_fingerprint_is_unchanged(self):
        with patch("rct.__main__.fingerprint", return_value="sha256:same"):
            self.assertEqual(self.cli("poll", "--webdav"), 0)
            self.put("jobs/j-0004.md", EDIT_JOB)
            self.assertEqual(self.cli("act", "--webdav"), 0)
        self.assertIn("j-0004 edit done", self.out)
        self.assertNotIn("unchanged", self.out)
        index = json.loads(self.stub.files["index.json"])
        self.assertEqual({j["id"]: j["status"] for j in index["jobs"]}["j-0004"], "done")

    def test_an_idle_act_reads_no_job_and_writes_nothing(self):
        self.put("jobs/j-0004.md", EDIT_JOB)
        self.cli("act", "--webdav")
        self.stub.log.clear()
        self.assertEqual(self.cli("act", "--webdav"), 0)
        self.assertEqual(self.out.strip(), "idle")
        self.assertEqual((self.stub.count("GET"), self.stub.count("PUT")), (0, 0))

    def test_a_second_run_while_one_is_active_says_busy(self):
        with state_lock(self.state.parent / "act") as acquired:
            self.assertTrue(acquired)
            self.assertEqual(self.cli("act", "--webdav"), 0)
        self.assertEqual(self.out.strip(), "busy")
        self.assertEqual(self.stub.log, [])

    def test_act_and_run_use_separate_locks(self):
        with state_lock(self.state.parent / "run") as acquired:
            self.assertTrue(acquired)
            self.assertEqual(self.cli("act", "--webdav"), 0)
        self.assertEqual(self.out.strip(), "idle")

    def test_a_failed_job_exits_1(self):
        self.put("jobs/j-0004.md", EDIT_JOB.replace("from: open", "from: doing"))
        self.assertEqual(self.cli("act", "--webdav"), 1)
        self.assertIn("j-0004 edit failed: stale", self.out)

    def test_run_reads_an_inbox_note_and_the_proposal_can_be_accepted_by_command(self):
        self.assertEqual(self.cli("run", "--webdav"), 0)
        self.assertIn("inbox done", self.out)
        self.assertIn("proposals/p-0002.md", self.stub.files)
        self.assertEqual(self.cli("apply", "p-0002", "--webdav"), 0)
        self.assertIn("p-0002 accepted -> t-0004", self.out)
        self.assertIn("tasks/t-0004-call-the-plumber.md", self.stub.files)
        self.assertIn("t-0004", self.stub.files["index.json"].decode())

    def test_reject_by_command_changes_only_the_proposal(self):
        self.cli("run", "--webdav")
        tasks = {p for p in self.stub.files if p.startswith("tasks/")}
        self.assertEqual(self.cli("reject", "p-0002", "--webdav"), 0)
        self.assertIn(b"status: rejected", self.stub.files["proposals/p-0002.md"])
        self.assertEqual({p for p in self.stub.files if p.startswith("tasks/")}, tasks)

    def test_unknown_proposal_exits_1(self):
        self.assertEqual(self.cli("apply", "p-0099", "--webdav"), 1)
        self.assertIn("refused: target not found", self.err)

    def test_proposal_id_must_be_well_formed(self):
        for bad in ("bogus", "p-1", "../p-0001", "p-0001; rm"):
            self.assertEqual(self.cli("apply", bad, "--webdav"), 2)
        self.assertEqual(self.stub.log, [])

    def test_run_needs_a_model_but_act_does_not(self):
        self.assertEqual(self.cli("run", "--webdav", drop=("RCT_LLM_URL",)), 2)
        self.assertIn("config error", self.err)
        self.assertEqual(self.stub.log, [])
        self.assertEqual(self.cli("act", "--webdav", drop=("RCT_LLM_URL", "RCT_LLM_MODEL")), 0)

    def test_run_with_the_model_down_exits_3_and_keeps_the_job(self):
        self.llm.mode = "error"
        self.assertEqual(self.cli("run", "--webdav"), 3)
        self.assertIn("LocalAI error", self.err)
        self.assertIn(b"status: queued", self.stub.files["jobs/j-0004.md"])

    def test_run_with_the_share_down_exits_3(self):
        self.stub.mode = "denied"
        self.assertEqual(self.cli("run", "--webdav"), 3)

    def test_usage_for_a_malformed_command(self):
        for args in (("act",), ("run", "--local"), ("apply", "--webdav"), ("reject", "p-0001")):
            self.assertEqual(self.cli(*args), 2)
            self.assertIn("usage", self.err)


class LaneWrapperTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer()
        self.stub.load_samples()
        self.addCleanup(self.stub.close)
        self.llm = StubLlm()
        self.addCleanup(self.llm.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        (folder / "pw").write_text(PASSWORD + "\n", encoding="utf-8")
        os.chmod(folder / "pw", 0o600)
        self.env_file = folder / "env"
        settings = {
            "RCT_WEBDAV_URL": self.stub.url, "RCT_WEBDAV_USER": "bot", "RCT_WEBDAV_ROOT": "Root",
            "RCT_PASSWORD_FILE": str(folder / "pw"), "RCT_STATE_FILE": str(folder / "state" / "poll.json"),
            "RCT_PYTHON": sys.executable, "RCT_LLM_URL": self.llm.url, "RCT_LLM_MODEL": "m",
        }
        self.env_file.write_text("".join(f"{k}={v}\n" for k, v in settings.items()), encoding="utf-8")
        os.chmod(self.env_file, 0o644)

    def run_wrapper(self, name, *args):
        env = {"PATH": os.environ["PATH"], "RCT_ENV_FILE": str(self.env_file)}
        result = subprocess.run([str(BIN / name), *args], env=env, capture_output=True, text=True, timeout=60)
        return result.returncode, result.stdout + result.stderr

    def test_wrappers_are_executable(self):
        for name in ("rct-act.sh", "rct-run.sh", "rct-decide.sh"):
            self.assertTrue((BIN / name).stat().st_mode & stat.S_IXUSR, name)

    def test_act_wrapper_runs_the_fast_lane(self):
        code, output = self.run_wrapper("rct-act.sh")
        self.assertEqual((code, output.strip()), (0, "idle"))

    def test_run_wrapper_then_decide_wrapper(self):
        code, output = self.run_wrapper("rct-run.sh")
        self.assertEqual(code, 0, output)
        self.assertIn("inbox done", output)
        code, output = self.run_wrapper("rct-decide.sh", "apply", "p-0002")
        self.assertEqual(code, 0, output)
        self.assertIn("accepted -> t-0004", output)
        self.assertNotIn(PASSWORD, output)

    def test_decide_wrapper_checks_its_arguments_before_touching_the_share(self):
        for args in ((), ("apply",), ("delete", "p-0002"), ("apply", "p-0002", "extra")):
            code, output = self.run_wrapper("rct-decide.sh", *args)
            self.assertEqual((code, "usage" in output), (2, True))
        self.assertEqual(self.stub.log, [])


if __name__ == "__main__":
    unittest.main()
