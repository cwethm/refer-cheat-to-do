import json
import tempfile
import unittest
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

    def test_committed_sample_index_is_current(self):
        committed = json.loads((SAMPLES / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(committed, build_index(SAMPLES))
