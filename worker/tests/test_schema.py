import tempfile
import unittest
from pathlib import Path

from rct.schema import validate_blocks, validate_document, validate_tree

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "RCT-test"

TASK = """---
schema: 1
type: task
id: t-0042
title: Fix roof
status: open
due: 2026-12-05
---
body
"""


def problems(path, text):
    return [str(p) for p in validate_document(path, text)]


class SampleTests(unittest.TestCase):
    def test_sample_tree_is_valid(self):
        self.assertEqual([], [str(p) for p in validate_tree(SAMPLES)])


class RecordTests(unittest.TestCase):
    def test_valid_task(self):
        self.assertEqual([], problems("tasks/t-0042-fix-roof.md", TASK))

    def test_filename_must_match_id(self):
        self.assertTrue(problems("tasks/t-0043-fix-roof.md", TASK))

    def test_wrong_prefix_for_type(self):
        text = TASK.replace("t-0042", "th-0042")
        self.assertTrue(any("prefix" in p for p in problems("tasks/th-0042-x.md", text)))

    def test_bad_status_and_due(self):
        text = TASK.replace("status: open", "status: finished").replace("2026-12-05", "soon")
        found = problems("tasks/t-0042-fix-roof.md", text)
        self.assertTrue(any("status" in p for p in found))
        self.assertTrue(any("due" in p for p in found))

    def test_wrong_folder(self):
        self.assertTrue(any("belongs in" in p for p in problems("threads/t-0042-fix-roof.md", TASK)))

    def test_missing_front_matter(self):
        self.assertTrue(problems("tasks/t-0042-x.md", "just text"))

    def test_unknown_fields_are_ignored(self):
        text = TASK.replace("---\nbody", "future_field: x\n---\nbody")
        self.assertEqual([], problems("tasks/t-0042-fix-roof.md", text))

    def test_unsafe_yaml_tag_is_rejected(self):
        text = TASK.replace("title: Fix roof", "title: !!python/object/apply:os.getcwd []")
        self.assertTrue(problems("tasks/t-0042-fix-roof.md", text))

    def test_remote_providers_require_remote_policy(self):
        text = (
            "---\nschema: 1\ntype: thread\nid: th-0009\ntitle: T\nstatus: active\n"
            "ai_policy: local\nai_providers: [openai]\n---\n"
        )
        self.assertTrue(any("requires" in p for p in problems("threads/th-0009-t.md", text)))


class BlockTests(unittest.TestCase):
    def test_balanced_exchange_with_multiple_answers(self):
        body = (
            "<!-- rct:prompt id=q-0001 -->\nx\n"
            "<!-- rct:answer id=a-0001 prompt=q-0001 -->\ny\n"
            "<!-- rct:answer id=a-0002 prompt=q-0001 -->\nz\n<!-- rct:end -->"
        )
        self.assertEqual([], validate_blocks(body))

    def test_unclosed_exchange(self):
        self.assertTrue(validate_blocks("<!-- rct:prompt id=q-0001 -->\nx"))

    def test_answer_without_prompt_is_flagged(self):
        self.assertTrue(validate_blocks("<!-- rct:answer id=a-0001 -->\nx\n<!-- rct:end -->"))

    def test_prompt_inside_open_exchange_is_flagged(self):
        body = "<!-- rct:prompt id=q-0001 -->\n<!-- rct:prompt id=q-0002 -->\n<!-- rct:end -->"
        self.assertTrue(validate_blocks(body))


class ProposalTests(unittest.TestCase):
    def test_target_path_traversal_rejected(self):
        text = (
            "---\nschema: 1\ntype: proposal\nid: p-0002\nsource_job: j-0001\n"
            "operation: update\ntarget_id: th-0001\ntarget_path: threads/../secrets.md\n"
            'target_etag: "x"\nbase_hash: sha256:00\nstatus: pending\n'
            "created: 2026-11-28T12:00:00Z\n---\n"
        )
        self.assertTrue(any("target_path" in p for p in problems("proposals/p-0002-x.md", text)))


class TreeTests(unittest.TestCase):
    def test_duplicate_ids_and_missing_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks").mkdir()
            text = TASK.replace("status: open", "status: open\nthread: th-0999")
            (root / "tasks" / "t-0042-a.md").write_text(text)
            (root / "tasks" / "t-0042-b.md").write_text(TASK)
            found = [str(p) for p in validate_tree(root)]
            self.assertTrue(any("duplicate id" in p for p in found))
            self.assertTrue(any("does not exist" in p for p in found))


if __name__ == "__main__":
    unittest.main()
