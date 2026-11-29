import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_webdav import PASSWORD, StubServer

WRAPPER = Path(__file__).resolve().parents[1] / "bin" / "rct-poll.sh"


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


if __name__ == "__main__":
    unittest.main()
