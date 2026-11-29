"""Share access for the worker: a local folder or Nextcloud over WebDAV.

See docs/slices/worker-1-webdav-reindex.md. The worker has no delete, move or create-folder code.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import os
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 1024 * 1024
MAX_LISTING_BYTES = 5 * 1024 * 1024
TIMEOUT_SECONDS = 10


class ConfigError(Exception):
    """Missing or unsafe configuration (exit code 2)."""


class ShareError(Exception):
    """Share unreachable, refused us, or sent something unusable (exit code 3)."""


class FileTooLarge(ShareError):
    """A file or listing is over the size the worker reads."""


class ConflictError(Exception):
    """A conditional write found the file changed (exit code 4)."""


@dataclass
class Document:
    data: bytes
    etag: str


def is_safe_name(name: str) -> bool:
    return bool(name) and name != "." and ".." not in name and "/" not in name and "\\" not in name and "\x00" not in name


class LocalShare:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.unsafe: list[str] = []

    def list(self, folder: str) -> list[str]:
        directory = self.root / folder
        if not directory.is_dir():
            return []
        return sorted(p.name for p in directory.glob("*.md") if p.is_file())

    def list_etags(self, folder: str) -> list[tuple[str, str]]:
        """Names with an ETag (content hash) per file, for cheap change detection."""
        entries = []
        for name in self.list(folder):
            document = self.read(f"{folder}/{name}")
            if document is not None:
                entries.append((name, document.etag))
        return entries

    def read(self, path: str) -> Document | None:
        file = self.root / path
        if not file.is_file():
            return None
        data = file.read_bytes()
        return Document(data, "sha256:" + hashlib.sha256(data).hexdigest())

    def write(self, path: str, data: bytes, if_match: str | None = None, if_none_match: bool = False) -> str | None:
        """Write a file under a condition; returns the new ETag."""
        target = self.root / path
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX)
            current = self.read(path)
            if if_none_match and current is not None:
                raise ConflictError(f"{path} already exists")
            if if_match is not None and (current is None or current.etag != if_match):
                raise ConflictError(f"{path} changed")
            with tempfile.TemporaryDirectory(prefix=".rct-", dir=target.parent) as tmp:
                temporary = Path(tmp) / target.name
                with temporary.open("xb") as output:
                    if current is not None:
                        os.fchmod(output.fileno(), stat.S_IMODE(target.stat().st_mode))
                    output.write(data)
                os.replace(temporary, target)
            return "sha256:" + hashlib.sha256(data).hexdigest()
        finally:
            os.close(directory_fd)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class WebDavShare:
    def __init__(self, base_url: str, user: str, password: str, root: str):
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")):
            raise ConfigError("RCT_WEBDAV_URL must use https")
        self.base = base_url.rstrip("/")
        self.host = parts.netloc
        self.root = root.strip("/")
        self.unsafe: list[str] = []
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self._auth = f"Basic {token}"
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _url(self, path: str) -> str:
        segments = [s for s in (self.root + "/" + path).split("/") if s]
        return self.base + "/" + "/".join(urllib.parse.quote(s, safe="") for s in segments)

    def _request(self, method: str, url: str, headers=None, body: bytes | None = None, cap: int = MAX_FILE_BYTES):
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", self._auth)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                data = response.read(cap + 1)
                if len(data) > cap:
                    raise FileTooLarge(f"{self.host}: response too large")
                return response.status, data, response.headers
        except urllib.error.HTTPError as error:
            error.close()
            return error.code, b"", error.headers
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ShareError(f"{self.host}: unreachable ({type(error).__name__})") from None

    def _fail(self, status: int):
        raise ShareError(f"{self.host}: unexpected status {status}")

    def _entries(self, folder: str) -> dict[str, str]:
        body = (
            b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
            b"<d:resourcetype/><d:getetag/></d:prop></d:propfind>"
        )
        status, data, _ = self._request(
            "PROPFIND", self._url(folder) + "/", {"Depth": "1", "Content-Type": "application/xml"}, body,
            MAX_LISTING_BYTES,
        )
        if status == 404:
            return {}
        if status != 207:
            self._fail(status)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ShareError(f"{self.host}: unsafe listing")
        try:
            tree = ET.fromstring(data)
        except ET.ParseError:
            raise ShareError(f"{self.host}: malformed listing") from None
        if tree.tag != "{DAV:}multistatus":
            raise ShareError(f"{self.host}: malformed listing")
        entries: dict[str, str] = {}
        for response in tree.iter("{DAV:}response"):
            href = response.findtext("{DAV:}href") or ""
            if response.find(".//{DAV:}collection") is not None:
                continue
            name = urllib.parse.unquote(href.rstrip("/").rsplit("/", 1)[-1])
            if not name.endswith(".md"):
                continue
            if not is_safe_name(name):
                if f"{folder}/{name}" not in self.unsafe:
                    self.unsafe.append(f"{folder}/{name}")
                continue
            entries[name] = (response.findtext(".//{DAV:}getetag") or "").strip()
        return entries

    def list(self, folder: str) -> list[str]:
        return sorted(self._entries(folder))

    def list_etags(self, folder: str) -> list[tuple[str, str]]:
        """Names with the server's ETag per file, from one PROPFIND (no file bodies are fetched)."""
        entries = self._entries(folder)
        if not all(entries.values()):
            raise ShareError(f"{self.host}: the server did not report ETags for {folder}/")
        return sorted(entries.items())

    def read(self, path: str) -> Document | None:
        status, data, headers = self._request("GET", self._url(path))
        if status == 404:
            return None
        if status != 200:
            self._fail(status)
        etag = (headers.get("ETag") or "").strip()
        return Document(data, etag)

    def write(self, path: str, data: bytes, if_match: str | None = None, if_none_match: bool = False) -> str | None:
        """PUT a file under a condition; returns the new ETag when the server reports it, else None."""
        kind = "application/json" if path.endswith(".json") else "text/markdown; charset=utf-8"
        headers = {"Content-Type": kind}
        if if_match is not None:
            if not if_match.strip():
                raise ShareError(f"{self.host}: missing ETag for {path}")
            headers["If-Match"] = if_match
        elif if_none_match:
            headers["If-None-Match"] = "*"
        status, _, response_headers = self._request("PUT", self._url(path), headers, data)
        if status == 412:
            raise ConflictError(f"{self.host}: {path} changed during the run")
        if status == 409:
            raise ShareError(f"{self.host}: the folder for {path} does not exist")
        if status not in (200, 201, 204):
            self._fail(status)
        return (response_headers.get("ETag") or response_headers.get("OC-ETag") or "").strip() or None


def share_from_env(env=None) -> WebDavShare:
    env = os.environ if env is None else env
    missing = [k for k in ("RCT_WEBDAV_URL", "RCT_WEBDAV_USER", "RCT_WEBDAV_ROOT", "RCT_PASSWORD_FILE") if not env.get(k)]
    if missing:
        raise ConfigError("missing setting(s): " + ", ".join(missing))
    password_file = Path(env["RCT_PASSWORD_FILE"])
    try:
        mode = password_file.stat().st_mode
        password = password_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise ConfigError("cannot read the password file") from None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError("the password file must not be accessible by group or others (chmod 600)")
    if not password:
        raise ConfigError("the password file is empty")
    return WebDavShare(env["RCT_WEBDAV_URL"], env["RCT_WEBDAV_USER"], password, env["RCT_WEBDAV_ROOT"])
