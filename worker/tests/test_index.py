import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rct.index import build_index, write_index

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "RCT-test"


class IndexTest(unittest.TestCase):
    def test_samples_are_indexed(self):
        index = build_index(SAMPLES)
        self.assertEqual(index["problems"], [])
        self.assertEqual(len(index["tasks"]), 3)
        self.assertEqual(len(index["threads"]), 2)
        self.assertEqual(len(index["proposals"]), 1)
        task = index["tasks"][0]
        self.assertTrue(task["path"].startswith("tasks/"))
        self.assertTrue(task["etag"].startswith("sha256:"))

    def test_invalid_file_is_reported_not_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks").mkdir()
            (root / "tasks" / "t-0001-bad.md").write_text("no front matter", encoding="utf-8")
            index = build_index(root)
            self.assertEqual(index["tasks"], [])
            self.assertEqual(len(index["problems"]), 1)

    def test_reindex_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks").mkdir()
            (root / "tasks" / "t-0001-a.md").write_text(
                "---\nschema: 1\ntype: task\nid: t-0001\ntitle: A\nstatus: open\n---\n", encoding="utf-8")
            write_index(root)
            first = (root / "index.json").read_bytes()
            write_index(root)
            self.assertEqual(first, (root / "index.json").read_bytes())
            self.assertEqual(json.loads(first)["tasks"][0]["id"], "t-0001")

    def test_old_finished_jobs_leave_the_index_but_open_ones_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs").mkdir()
            now = datetime.now(timezone.utc)

            def job(number, status, age_days):
                stamp = (now - timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
                (root / "jobs" / f"j-{number:04d}.md").write_text(
                    f"---\nschema: 1\ntype: job\nid: j-{number:04d}\nkind: apply\ntarget: p-0001\n"
                    f"status: {status}\ncreated: {stamp}\nupdated: {stamp}\nattempts: 0\nreason: stale\n---\n",
                    encoding="utf-8",
                )

            job(1, "done", 40)
            job(2, "failed", 40)
            job(3, "queued", 40)
            job(4, "running", 40)
            job(5, "done", 2)
            index = build_index(root)
            self.assertEqual([j["id"] for j in index["jobs"]], ["j-0003", "j-0004", "j-0005"])
            self.assertEqual(index["problems"], [])
            self.assertEqual(index["jobs"][2]["reason"], "stale")
            self.assertEqual(index["jobs"][2]["target"], "p-0001")

    def test_committed_sample_index_is_current(self):
        committed = json.loads((SAMPLES / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(committed, build_index(SAMPLES))
