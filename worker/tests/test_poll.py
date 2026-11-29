import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rct.__main__ import main
from rct.poll import default_state_file, fingerprint, state_lock
from rct.share import WebDavShare
from tests.test_webdav import PASSWORD, PREFIX, StubServer

TASK = (
    b"---\nschema: 1\ntype: task\nid: t-0009\ntitle: New\nstatus: open\ntags: []\n"
    b"modified: 2026-11-28T13:00:00-07:00\n---\n"
)


class PollTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer()
        self.stub.load_samples()
        self.addCleanup(self.stub.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        password = Path(self.tmp.name) / "pw"
        password.write_text(PASSWORD + "\n", encoding="utf-8")
        os.chmod(password, 0o600)
        self.state = Path(self.tmp.name) / "state" / "poll.json"
        self.env = {
            "RCT_WEBDAV_URL": self.stub.url,
            "RCT_WEBDAV_USER": "bot",
            "RCT_WEBDAV_ROOT": "Root",
            "RCT_PASSWORD_FILE": str(password),
            "RCT_STATE_FILE": str(self.state),
        }

    def poll(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, self.env), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["rct", "poll", "--webdav"])
        self.output = stdout.getvalue() + stderr.getvalue()
        return code

    def share(self):
        return WebDavShare(self.stub.url, "bot", PASSWORD, "Root")

    def edit_task(self):
        self.stub.files["tasks/t-0009-new.md"] = TASK
        self.stub.versions["tasks/t-0009-new.md"] = self.stub.versions.get("tasks/t-0009-new.md", 0) + 1

    def test_first_poll_reindexes_and_saves_private_state(self):
        self.assertEqual(self.poll(), 0)
        self.assertIn("indexed 8 record(s), 0 problem(s)", self.output)
        self.assertEqual(self.stub.count("PUT"), 1)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state.parent.stat().st_mode), 0o700)
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved["version"], 1)
        self.assertTrue(saved["fingerprint"].startswith("sha256:"))

    def test_idle_poll_reads_no_content_and_writes_nothing(self):
        self.poll()
        self.stub.log.clear()
        self.assertEqual(self.poll(), 0)
        self.assertEqual(self.output.strip(), "unchanged")
        self.assertEqual(self.stub.count("GET"), 0)
        self.assertEqual(self.stub.count("PUT"), 0)
        self.assertEqual(self.stub.count("PROPFIND"), 4)

    def test_edit_triggers_exactly_one_reindex(self):
        self.poll()
        self.stub.log.clear()
        self.edit_task()
        self.assertEqual(self.poll(), 0)
        self.assertEqual(self.stub.count("PUT"), 1)
        self.assertIn("t-0009", self.stub.files["index.json"].decode())
        self.stub.log.clear()
        self.poll()
        self.assertEqual(self.output.strip(), "unchanged")
        self.assertEqual(self.stub.count("PUT"), 0)

    def test_own_index_write_does_not_change_fingerprint(self):
        before = fingerprint(self.share())
        self.poll()
        self.assertIn("index.json", self.stub.files)
        self.assertEqual(fingerprint(self.share()), before)
        self.stub.versions["index.json"] += 1
        self.assertEqual(fingerprint(self.share()), before)

    def test_unsafe_name_changes_fingerprint_once(self):
        before = fingerprint(self.share())
        self.stub.extra_hrefs = [PREFIX + "tasks/a%2Fb.md"]
        share = self.share()
        self.assertNotEqual(fingerprint(share), before)
        self.assertEqual(fingerprint(share), fingerprint(self.share()))

    def test_unsafe_names_are_reported_once_by_a_poll(self):
        self.stub.extra_hrefs = [PREFIX + "tasks/a%2Fb.md"]
        self.poll()
        problems = json.loads(self.stub.files["index.json"])["problems"]
        self.assertEqual(len([p for p in problems if "unsafe" in p["message"]]), 1)

    def test_conflict_keeps_state_and_next_poll_retries(self):
        self.stub.mode = "conflict"
        self.assertEqual(self.poll(), 4)
        self.assertFalse(self.state.exists())
        self.stub.mode = "ok"
        self.assertEqual(self.poll(), 0)
        self.assertTrue(self.state.exists())

    def test_share_error_keeps_state(self):
        self.stub.mode = "denied"
        self.assertEqual(self.poll(), 3)
        self.assertIn("401", self.output)
        self.assertFalse(self.state.exists())

    def test_missing_listing_etag_is_a_share_error(self):
        self.stub.mode = "no_listing_etag"
        self.assertEqual(self.poll(), 3)
        self.assertIn("ETag", self.output)
        self.assertFalse(self.state.exists())

    def test_unusable_state_file_costs_one_extra_reindex(self):
        for content in ("", "not json", "[]", '{"version": 2, "fingerprint": "x"}', '{"version": 1}'):
            with self.subTest(content=content):
                self.poll()
                self.state.write_text(content)
                self.stub.log.clear()
                self.assertEqual(self.poll(), 0)
                self.assertIn("indexed", self.output)
                self.assertEqual(json.loads(self.state.read_text())["version"], 1)
                self.stub.log.clear()
                self.poll()
                self.assertEqual(self.output.strip(), "unchanged")

    def test_overlapping_poll_exits_busy_without_requests(self):
        with state_lock(self.state) as held:
            self.assertTrue(held)
            self.assertEqual(self.poll(), 0)
        self.assertEqual(self.output.strip(), "busy")
        self.assertEqual(self.stub.log, [])
        self.assertEqual(self.poll(), 0)
        self.assertIn("indexed", self.output)

    def test_unwritable_state_folder_fails_before_any_request(self):
        blocker = Path(self.tmp.name) / "blocker"
        blocker.write_text("a file, not a folder")
        self.env["RCT_STATE_FILE"] = str(blocker / "poll.json")
        self.assertEqual(self.poll(), 2)
        self.assertIn("state folder", self.output)
        self.assertEqual(self.stub.log, [])

    def test_missing_settings_is_a_config_error(self):
        del self.env["RCT_WEBDAV_USER"]
        self.assertEqual(self.poll(), 2)
        self.assertIn("RCT_WEBDAV_USER", self.output)

    def test_password_never_reaches_output_or_state(self):
        self.poll()
        self.assertNotIn(PASSWORD, self.output)
        self.assertNotIn(PASSWORD, self.state.read_text())

    def test_default_state_file(self):
        self.assertEqual(default_state_file({"RCT_STATE_FILE": "/x/p.json"}), Path("/x/p.json"))
        self.assertEqual(default_state_file({}), Path.home() / ".local" / "state" / "rct" / "poll.json")


if __name__ == "__main__":
    unittest.main()
