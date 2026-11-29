import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_llm import StubLlm
from tests.test_webdav import PASSWORD, StubServer

WRAPPER = Path(__file__).resolve().parents[1] / "bin" / "rct-poll.sh"
EXTRACT_WRAPPER = Path(__file__).resolve().parents[1] / "bin" / "rct-extract.sh"


class WrapperTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer()
        self.stub.load_samples()
        self.addCleanup(self.stub.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        (folder / "pw").write_text(PASSWORD + "\n", encoding="utf-8")
        os.chmod(folder / "pw", 0o600)
        self.env_file = folder / "env"
        self.write_env(RCT_PYTHON=sys.executable)

    def write_env(self, mode=0o644, **overrides):
        folder = Path(self.tmp.name)
        settings = {
            "RCT_WEBDAV_URL": self.stub.url,
            "RCT_WEBDAV_USER": "bot",
            "RCT_WEBDAV_ROOT": "Root",
            "RCT_PASSWORD_FILE": str(folder / "pw"),
            "RCT_STATE_FILE": str(folder / "state" / "poll.json"),
        }
        settings.update(overrides)
        self.env_file.write_text("".join(f"{key}={value}\n" for key, value in settings.items()), encoding="utf-8")
        os.chmod(self.env_file, mode)

    def run_wrapper(self):
        env = {"PATH": os.environ["PATH"], "RCT_ENV_FILE": str(self.env_file)}
        result = subprocess.run([str(WRAPPER)], env=env, capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout + result.stderr

    def test_wrapper_is_executable(self):
        self.assertTrue(WRAPPER.stat().st_mode & stat.S_IXUSR)

    def test_runs_poll_from_env_file_only(self):
        code, output = self.run_wrapper()
        self.assertEqual((code, "indexed 8 record(s), 0 problem(s)" in output), (0, True))
        code, output = self.run_wrapper()
        self.assertEqual((code, output.strip()), (0, "unchanged"))
        self.assertNotIn(PASSWORD, output)

    def test_missing_env_file_is_a_config_error(self):
        self.env_file.unlink()
        code, output = self.run_wrapper()
        self.assertEqual(code, 2)
        self.assertIn("not found", output)

    def test_writable_env_file_is_refused(self):
        self.write_env(mode=0o664)
        code, output = self.run_wrapper()
        self.assertEqual(code, 2)
        self.assertIn("not be writable", output)
        self.assertEqual(self.stub.log, [])

    def test_missing_python_is_a_config_error(self):
        self.write_env(RCT_PYTHON="/nonexistent/python")
        code, output = self.run_wrapper()
        self.assertEqual(code, 2)
        self.assertIn("RCT_PYTHON", output)


class ExtractWrapperTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubLlm()
        self.addCleanup(self.stub.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.env_file = self.folder / "env"
        self.env_file.write_text(
            f"RCT_PYTHON={sys.executable}\nRCT_LLM_URL={self.stub.url}\nRCT_LLM_MODEL=test-model\n", encoding="utf-8"
        )
        os.chmod(self.env_file, 0o644)
        (self.folder / "note.md").write_text("Call the plumber Tuesday.", encoding="utf-8")

    def run_wrapper(self, *args):
        env = {"PATH": os.environ["PATH"], "RCT_ENV_FILE": str(self.env_file)}
        result = subprocess.run(
            [str(EXTRACT_WRAPPER), *args], env=env, capture_output=True, text=True, timeout=30, cwd=self.folder
        )
        return result.returncode, result.stdout + result.stderr

    def test_is_executable(self):
        self.assertTrue(EXTRACT_WRAPPER.stat().st_mode & stat.S_IXUSR)

    def test_extracts_a_relative_note_path(self):
        code, output = self.run_wrapper("note.md")
        self.assertEqual(code, 0)
        self.assertIn("1. Call the plumber", output)

    def test_needs_exactly_one_note(self):
        for args in ((), ("a.md", "b.md")):
            code, output = self.run_wrapper(*args)
            self.assertEqual((code, "usage" in output), (2, True))
        self.assertEqual(self.stub.requests, [])


if __name__ == "__main__":
    unittest.main()
