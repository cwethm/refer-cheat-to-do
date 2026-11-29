import contextlib
import io
import json
import multiprocessing
import os
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, unquote

from rct.__main__ import main
from rct.index import build_index, render_index, write_index
from rct.share import (
    MAX_FILE_BYTES,
    ConfigError,
    ConflictError,
    FileTooLarge,
    LocalShare,
    ShareError,
    WebDavShare,
    share_from_env,
)

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "RCT-test"
PREFIX = "/dav/files/bot/Root/"
PASSWORD = "s3cret-app-password"


class StubServer:
    """Tiny in-memory WebDAV server rooted at PREFIX."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.versions: dict[str, int] = {}
        self.content_types: dict[str, str | None] = {}
        self.log: list[tuple[str, str]] = []
        self.mode = "ok"
        self.extra_hrefs: list[str] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body=b"", headers=None):
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _gate(self):
                stub.log.append((self.command, unquote(self.path)))
                if stub.mode == "redirect":
                    self._send(302, headers={"Location": "http://example.invalid/x"})
                    return False
                if self.headers.get("Authorization") is None or stub.mode == "denied":
                    self._send(401)
                    return False
                return True

            def do_PROPFIND(self):
                if not self._gate():
                    return
                if stub.mode == "bad_listing":
                    self._send(207, b"<error/>")
                    return
                folder = unquote(self.path)[len(PREFIX):].strip("/")
                hrefs = [
                    PREFIX + path
                    for path in sorted(stub.files)
                    if path.rsplit("/", 1)[0] == folder and "/" in path
                ] + (stub.extra_hrefs if folder == "tasks" else [])
                def etag(href):
                    if stub.mode == "no_listing_etag":
                        return ""
                    return f'<d:getetag>"v{stub.versions.get(href[len(PREFIX):], 1)}"</d:getetag>'

                items = "".join(
                    f"<d:response><d:href>{quote(h, safe='/%')}</d:href><d:propstat><d:prop><d:resourcetype/>"
                    f"{etag(h)}</d:prop></d:propstat></d:response>"
                    for h in hrefs
                )
                items = (
                    f"<d:response><d:href>{PREFIX}{folder}/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/>"
                    "</d:resourcetype></d:prop></d:propstat></d:response>" + items
                )
                body = f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">{items}</d:multistatus>'.encode()
                self._send(207, body)

            def do_GET(self):
                if not self._gate():
                    return
                path = unquote(self.path)[len(PREFIX):]
                if stub.mode == "huge":
                    self._send(200, b"x" * (2 * 1024 * 1024))
                elif path in stub.files:
                    headers = {} if stub.mode == "no_etag" else {"ETag": f'"v{stub.versions[path]}"'}
                    self._send(200, stub.files[path], headers)
                else:
                    self._send(404)

            def do_PUT(self):
                if not self._gate():
                    return
                path = unquote(self.path)[len(PREFIX):]
                length = int(self.headers.get("Content-Length", 0))
                data = self.rfile.read(length)
                match = self.headers.get("If-Match")
                none_match = self.headers.get("If-None-Match")
                exists = path in stub.files
                if stub.mode == "no_folder":
                    self._send(409)
                    return
                stub.content_types[path] = self.headers.get("Content-Type")
                if stub.mode == "conflict" or (none_match == "*" and exists) or (
                    match is not None and (not exists or match != f'"v{stub.versions[path]}"')
                ):
                    self._send(412)
                    return
                stub.files[path] = data
                stub.versions[path] = stub.versions.get(path, 0) + 1
                headers = {} if stub.mode == "no_put_etag" else {"ETag": f'"v{stub.versions[path]}"'}
                self._send(204 if exists else 201, headers=headers)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/dav/files/bot"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def load_samples(self):
        for file in SAMPLES.rglob("*.md"):
            relative = file.relative_to(SAMPLES).as_posix()
            self.files[relative] = file.read_bytes()
            self.versions[relative] = 1

    def count(self, method):
        return sum(1 for m, _ in self.log if m == method)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class WebDavShareTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer()
        self.stub.load_samples()
        self.addCleanup(self.stub.close)
        self.share = WebDavShare(self.stub.url, "bot", PASSWORD, "Root")

    def test_index_matches_local_index(self):
        self.assertEqual(render_index(build_index(self.share)), render_index(build_index(SAMPLES)))

    def test_write_creates_then_skips_when_unchanged(self):
        write_index(self.share)
        self.assertEqual(self.stub.count("PUT"), 1)
        self.assertEqual(self.stub.files["index.json"], (SAMPLES / "index.json").read_bytes())
        write_index(self.share)
        self.assertEqual(self.stub.count("PUT"), 1)

    def test_changed_content_writes_once_with_if_match(self):
        write_index(self.share)
        self.stub.versions["tasks/t-0009-new.md"] = 1
        self.stub.files["tasks/t-0009-new.md"] = (
            b"---\nschema: 1\ntype: task\nid: t-0009\ntitle: New\nstatus: open\ntags: []\n"
            b"modified: 2026-11-28T13:00:00-07:00\n---\n"
        )
        write_index(self.share)
        self.assertEqual(self.stub.count("PUT"), 2)
        self.assertIn("t-0009", self.stub.files["index.json"].decode())

    def test_conflict_is_not_forced(self):
        self.stub.mode = "conflict"
        with self.assertRaises(ConflictError):
            write_index(self.share)
        self.assertNotIn("index.json", self.stub.files)

    def test_auth_failure_hides_password(self):
        self.stub.mode = "denied"
        with self.assertRaises(ShareError) as caught:
            build_index(self.share)
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertIn("401", str(caught.exception))

    def test_redirect_is_not_followed(self):
        self.stub.mode = "redirect"
        with self.assertRaises(ShareError):
            build_index(self.share)
        self.assertEqual({path for _, path in self.stub.log}, {PREFIX + "tasks/"})

    def test_oversize_file_rejected(self):
        self.stub.mode = "huge"
        with self.assertRaises(FileTooLarge):
            self.share.read("tasks/t-0001-x.md")

    def test_write_returns_the_new_etag_and_sets_the_content_type(self):
        etag = self.share.write("jobs/j-0004.md", b"---\n---\n", if_none_match=True)
        self.assertEqual(etag, self.share.read("jobs/j-0004.md").etag)
        self.assertEqual(self.stub.content_types["jobs/j-0004.md"], "text/markdown; charset=utf-8")
        self.share.write("index.json", b"{}")
        self.assertEqual(self.stub.content_types["index.json"], "application/json")

    def test_write_without_an_etag_header_returns_none(self):
        self.stub.mode = "no_put_etag"
        self.assertIsNone(self.share.write("jobs/j-0004.md", b"x", if_none_match=True))

    def test_creating_an_existing_file_is_a_conflict(self):
        with self.assertRaises(ConflictError):
            self.share.write("jobs/j-0001-thread-prompt.md", b"x", if_none_match=True)

    def test_write_into_a_missing_folder_is_a_share_error(self):
        self.stub.mode = "no_folder"
        with self.assertRaises(ShareError) as caught:
            self.share.write("proposals/p-0002.md", b"x", if_none_match=True)
        self.assertIn("folder", str(caught.exception))

    def test_unsafe_listing_names_skipped_and_reported(self):
        self.stub.extra_hrefs = [
            PREFIX + "tasks/..%5Cevil.md", PREFIX + "tasks/a%2Fb.md", PREFIX + "tasks/t-0001-a..b.md",
        ]
        index = build_index(self.share)
        self.assertEqual(len(index["tasks"]), 3)
        self.assertEqual(len([p for p in index["problems"] if "unsafe" in p["message"]]), 3)
        self.assertNotIn(("GET", PREFIX + "tasks/t-0001-a..b.md"), self.stub.log)

    def test_bad_listing_does_not_replace_index(self):
        self.stub.files["index.json"] = b"existing"
        self.stub.versions["index.json"] = 1
        self.stub.mode = "bad_listing"
        with self.assertRaises(ShareError):
            write_index(self.share)
        self.assertEqual(self.stub.files["index.json"], b"existing")
        self.assertEqual(self.stub.count("PUT"), 0)

    def test_missing_etag_never_sends_unconditional_put(self):
        self.stub.files["index.json"] = b"existing"
        self.stub.versions["index.json"] = 1
        self.stub.mode = "no_etag"
        with self.assertRaises(ShareError):
            write_index(self.share)
        self.assertEqual(self.stub.files["index.json"], b"existing")
        self.assertEqual(self.stub.count("PUT"), 0)

    def test_missing_etag_allows_unchanged_index(self):
        write_index(self.share)
        self.stub.mode = "no_etag"
        write_index(self.share)
        self.assertEqual(self.stub.count("PUT"), 1)

    def test_oversize_index_is_not_published(self):
        self.stub.files["index.json"] = b"existing"
        self.stub.versions["index.json"] = 1
        with patch("rct.index.render_index", return_value=b"x" * (MAX_FILE_BYTES + 1)):
            with self.assertRaises(ShareError):
                write_index(self.share)
        self.assertEqual(self.stub.files["index.json"], b"existing")
        self.assertEqual(self.stub.count("PUT"), 0)

    def test_unreachable_host(self):
        share = WebDavShare("http://127.0.0.1:9/dav", "bot", PASSWORD, "Root")
        with self.assertRaises(ShareError) as caught:
            share.list("tasks")
        self.assertNotIn(PASSWORD, str(caught.exception))

    def test_remote_http_rejected(self):
        with self.assertRaises(ConfigError):
            WebDavShare("http://cloud.example.com/dav", "bot", PASSWORD, "Root")


def _concurrent_write(root, data, match, entered, release, results):
    class PausingShare(LocalShare):
        def read(self, path):
            result = super().read(path)
            entered.set()
            if release is not None and not release.wait(5):
                raise RuntimeError("timed out waiting for other writer")
            return result

    try:
        PausingShare(Path(root)).write("index.json", data, if_match=match, if_none_match=match is None)
        results.put("written")
    except ConflictError:
        results.put("conflict")
    except Exception as error:
        results.put(type(error).__name__)


class LocalShareTest(unittest.TestCase):
    def test_write_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            share = LocalShare(Path(tmp))
            share.write("index.json", b"a", if_none_match=True)
            with self.assertRaises(ConflictError):
                share.write("index.json", b"b", if_none_match=True)
            with self.assertRaises(ConflictError):
                share.write("index.json", b"b", if_match="sha256:stale")
            share.write("index.json", b"b", if_match=share.read("index.json").etag)

    def test_unchanged_local_index_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks").mkdir()
            write_index(root)
            before = (root / "index.json").stat().st_mtime_ns
            write_index(root)
            self.assertEqual((root / "index.json").stat().st_mtime_ns, before)

    def test_concurrent_writes_are_guarded_for_creation_and_update(self):
        ctx = multiprocessing.get_context("fork")
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                share = LocalShare(root)
                if existing:
                    (root / "index.json").write_bytes(b"old")
                match = share.read("index.json").etag if existing else None
                first_entered, second_entered, release = ctx.Event(), ctx.Event(), ctx.Event()
                results = ctx.Queue()
                first = ctx.Process(target=_concurrent_write, args=(tmp, b"first", match, first_entered, release, results))
                second = ctx.Process(target=_concurrent_write, args=(tmp, b"second", match, second_entered, None, results))
                first.start()
                try:
                    self.assertTrue(first_entered.wait(5))
                    second.start()
                    self.assertFalse(second_entered.wait(0.3))
                finally:
                    release.set()
                    first.join(5)
                    if second.pid is not None:
                        second.join(5)
                    for process in (first, second):
                        if process.is_alive():
                            process.terminate()
                            process.join()
                self.assertEqual(first.exitcode, 0)
                self.assertEqual(second.exitcode, 0)
                self.assertCountEqual([results.get(timeout=2), results.get(timeout=2)], ["written", "conflict"])
                self.assertEqual((root / "index.json").read_bytes(), b"first")
                results.close()

    def test_failed_atomic_replace_keeps_old_index_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "index.json"
            target.write_bytes(b"old")
            share = LocalShare(root)
            with patch("rct.share.os.replace", side_effect=OSError("failure")):
                with self.assertRaises(OSError):
                    share.write("index.json", b"new", if_match=share.read("index.json").etag)
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(list(root.iterdir()), [target])

    def test_atomic_replace_preserves_existing_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "index.json"
            target.write_bytes(b"old")
            target.chmod(0o640)
            share = LocalShare(Path(tmp))
            share.write("index.json", b"new", if_match=share.read("index.json").etag)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_index_size_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "index.json"
            target.write_bytes(b"old")
            with patch("rct.index.render_index", return_value=b"x" * (MAX_FILE_BYTES + 1)):
                with self.assertRaises(ShareError):
                    write_index(root)
            self.assertEqual(target.read_bytes(), b"old")
            with patch("rct.index.render_index", return_value=b"x" * MAX_FILE_BYTES):
                write_index(root)
            self.assertEqual(target.stat().st_size, MAX_FILE_BYTES)

    def test_aggregate_index_size_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tasks = root / "tasks"
            tasks.mkdir()
            target = root / "index.json"
            target.write_bytes(b"old")
            for number in range(80):
                record_id = f"t-{number:04d}"
                (tasks / f"{record_id}-a.md").write_text(
                    f"---\nschema: 1\ntype: task\nid: {record_id}\ntitle: {'a' * 14000}\nstatus: open\n---\n",
                    encoding="utf-8",
                )
            with self.assertRaises(ShareError):
                write_index(root)
            self.assertEqual(target.read_bytes(), b"old")


class ConfigTest(unittest.TestCase):
    def _env(self, directory, mode=0o600):
        password = Path(directory) / "pw"
        password.write_text(PASSWORD + "\n", encoding="utf-8")
        os.chmod(password, mode)
        return {
            "RCT_WEBDAV_URL": "https://cloud.example.com/dav/files/bot",
            "RCT_WEBDAV_USER": "bot",
            "RCT_WEBDAV_ROOT": "Root",
            "RCT_PASSWORD_FILE": str(password),
        }

    def test_valid_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsInstance(share_from_env(self._env(tmp)), WebDavShare)

    def test_missing_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env(tmp)
            del env["RCT_WEBDAV_USER"]
            with self.assertRaises(ConfigError) as caught:
                share_from_env(env)
            self.assertIn("RCT_WEBDAV_USER", str(caught.exception))

    def test_group_readable_password_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                share_from_env(self._env(tmp, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP))

    def test_invalid_utf8_password_is_a_safe_cli_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env(tmp)
            Path(env["RCT_PASSWORD_FILE"]).write_bytes(b"\xffsecret")
            stderr = io.StringIO()
            with patch.dict(os.environ, env), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["rct", "reindex", "--webdav"]), 2)
            self.assertIn("config error: cannot read the password file", stderr.getvalue())
            self.assertNotIn("secret", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
