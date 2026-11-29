"""LocalAI client (OpenAI-compatible chat completions).

See docs/slices/localai-1-inbox-task-proposals.md. The model is untrusted: this module only moves
text to it and back, with limits. Nothing here writes to the share.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .share import ConfigError, _NoRedirect

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_ERROR_DETAIL = 200


class LlmError(Exception):
    """LocalAI unreachable, too slow, refused us, or sent something unusable (exit code 3)."""


@dataclass(frozen=True)
class LlmConfig:
    endpoint: str
    host: str
    model: str
    key: str | None
    timeout: int
    max_tokens: int
    max_note_bytes: int
    json_mode: bool
    answer_tokens: int = 600


@dataclass(frozen=True)
class Reply:
    content: str
    finish_reason: str
    prompt_tokens: int | None
    completion_tokens: int | None
    seconds: float


def _number(env, name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _read_key(path: str) -> str:
    key_file = Path(path)
    try:
        mode = key_file.stat().st_mode
        key = key_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise ConfigError("cannot read the LocalAI key file") from None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError("the LocalAI key file must not be accessible by group or others (chmod 600)")
    if not key:
        raise ConfigError("the LocalAI key file is empty")
    return key


def llm_from_env(env=None) -> LlmConfig:
    env = os.environ if env is None else env
    missing = [k for k in ("RCT_LLM_URL", "RCT_LLM_MODEL") if not env.get(k)]
    if missing:
        raise ConfigError("missing setting(s): " + ", ".join(missing))
    base = env["RCT_LLM_URL"].strip()
    parts = urllib.parse.urlsplit(base)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")):
        raise ConfigError("RCT_LLM_URL must use https")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("RCT_LLM_URL must not contain credentials, a query or a fragment")
    base = base.rstrip("/")
    endpoint = base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")
    key = _read_key(env["RCT_LLM_KEY_FILE"]) if env.get("RCT_LLM_KEY_FILE") else None
    return LlmConfig(
        endpoint=endpoint,
        host=parts.netloc,
        model=env["RCT_LLM_MODEL"].strip(),
        key=key,
        timeout=_number(env, "RCT_LLM_TIMEOUT", 1800, 5, 7200),
        max_tokens=_number(env, "RCT_LLM_MAX_TOKENS", 400, 16, 4096),
        max_note_bytes=_number(env, "RCT_LLM_MAX_NOTE_BYTES", 4096, 64, 65536),
        json_mode=env.get("RCT_LLM_JSON_MODE", "on").strip().lower() not in ("off", "0", "false", "no"),
        answer_tokens=_number(env, "RCT_LLM_ANSWER_TOKENS", 600, 16, 4096),
    )


def _error_detail(error: urllib.error.HTTPError) -> str:
    try:
        message = json.loads(error.read(2048)).get("error", {}).get("message", "")
    except (ValueError, AttributeError, OSError):
        return ""
    if not isinstance(message, str):
        return ""
    message = re.sub(r"[^\x20-\x7e]", " ", message).strip()[:MAX_ERROR_DETAIL]
    return f": {message}" if message else ""


def _count(usage, name: str) -> int | None:
    value = usage.get(name) if isinstance(usage, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def chat(config: LlmConfig, messages: list[dict]) -> Reply:
    """One chat completion. Blocks until the model answers or the timeout passes."""
    body = {"model": config.model, "messages": messages, "max_tokens": config.max_tokens, "temperature": 0.1}
    if config.json_mode:
        body["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(config.endpoint, data=json.dumps(body).encode(), method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    if config.key:
        request.add_header("Authorization", f"Bearer {config.key}")
    opener = urllib.request.build_opener(_NoRedirect)
    started = time.monotonic()
    try:
        with opener.open(request, timeout=config.timeout) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        detail = _error_detail(error)
        error.close()
        raise LlmError(f"{config.host}: status {error.code}{detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise LlmError(f"{config.host}: unreachable or timed out ({type(error).__name__})") from None
    seconds = time.monotonic() - started
    if len(data) > MAX_RESPONSE_BYTES:
        raise LlmError(f"{config.host}: response too large")
    try:
        payload = json.loads(data)
        choice = payload["choices"][0]
        content = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LlmError(f"{config.host}: malformed response") from None
    if not isinstance(content, str):
        raise LlmError(f"{config.host}: the model returned no text")
    usage = payload.get("usage") if isinstance(payload, dict) else None
    finish = choice.get("finish_reason")
    return Reply(
        content=content,
        finish_reason=finish if isinstance(finish, str) else "",
        prompt_tokens=_count(usage, "prompt_tokens"),
        completion_tokens=_count(usage, "completion_tokens"),
        seconds=seconds,
    )
