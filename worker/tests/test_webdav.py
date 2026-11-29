import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from rct.index import build_index, render_index, write_index
from rct.share import (
    ConfigError,
    ConflictError,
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
                folder = unquote(self.path)[len(PREFIX):].strip("/")
                hrefs = [
                    PREFIX + path
                    for path in sorted(stub.files)
                    if path.rsplit("/", 1)[0] == folder and "/" in path
                ] + (stub.extra_hrefs if folder == "tasks" else [])
                items = "".join(
                    f"<d:response><d:href>{quote(h, safe='/%')}</d:href><d:propstat><d:prop><d:resourcetype/></d:prop></d:propstat></d:response>"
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
                    self._send(200, stub.files[path], {"ETag": f'"v{stub.versions[path]}"'})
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
                if stub.mode == "conflict" or (none_match == "*" and exists) or (
                    match is not None and (not exists or match != f'"v{stub.versions[path]}"')
                ):
                    self._send(412)
                    return
                stub.files[path] = data
                stub.versions[path] = stub.versions.get(path, 0) + 1
                self._send(204 if exists else 201)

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
        with self.assertRaises(ShareError):
            self.share.read("tasks/t-0001-x.md")

    def test_unsafe_listing_names_skipped_and_reported(self):
        self.stub.extra_hrefs = [PREFIX + "tasks/..%5Cevil.md", PREFIX + "tasks/a%2Fb.md"]
        index = build_index(self.share)
        self.assertEqual(len(index["tasks"]), 3)
        self.assertEqual(len([p for p in index["problems"] if "unsafe" in p["message"]]), 2)

    def test_unreachable_host(self):
        share = WebDavShare("http://127.0.0.1:9/dav", "bot", PASSWORD, "Root")
        with self.assertRaises(ShareError) as caught:
            share.list("tasks")
        self.assertNotIn(PASSWORD, str(caught.exception))

    def test_remote_http_rejected(self):
        with self.assertRaises(ConfigError):
            WebDavShare("http://cloud.example.com/dav", "bot", PASSWORD, "Root")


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


if __name__ == "__main__":
    unittest.main()
