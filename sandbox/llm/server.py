"""A stand-in for LocalAI that serves canned replies to the worker (sandbox only).

POST /v1/chat/completions   pops the next scripted reply (see /_script); the default reply is plain text
GET  /v1/models             lists one model
POST /_script               {"replies": [{"content": "...", "status": 200, "delay": 0}, ...]} sets the queue
POST /_reset                clears the queue and the request log
GET  /_requests             the chat requests seen so far (model, response_format, messages)

A reply spec may also carry "raw": a string sent as the whole body instead of a chat reply.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
STATE = {"replies": [], "requests": []}
DEFAULT = {"content": "Stub default reply.", "status": 200, "delay": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, payload):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the client gave up (timeout test)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if self.path == "/v1/models":
            self._send(200, {"object": "list", "data": [{"id": "sandbox-stub", "object": "model"}]})
        elif self.path == "/_requests":
            with LOCK:
                self._send(200, STATE["requests"])
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        data = self._body()
        if self.path == "/_script":
            with LOCK:
                STATE["replies"] = list(data.get("replies", []))
            self._send(200, {"queued": len(data.get("replies", []))})
        elif self.path == "/_reset":
            with LOCK:
                STATE["replies"] = []
                STATE["requests"] = []
            self._send(200, {})
        elif self.path in ("/v1/chat/completions", "/chat/completions"):
            with LOCK:
                STATE["requests"].append(
                    {
                        "model": data.get("model"),
                        "response_format": data.get("response_format"),
                        "max_tokens": data.get("max_tokens"),
                        "messages": data.get("messages"),
                    }
                )
                spec = STATE["replies"].pop(0) if STATE["replies"] else DEFAULT
            if spec.get("delay"):
                time.sleep(spec["delay"])
            if "raw" in spec:
                self._send(spec.get("status", 200), spec["raw"].encode())
            elif spec.get("status", 200) != 200:
                self._send(spec["status"], {"error": {"message": spec.get("content", "stub error")}})
            else:
                self._send(
                    200,
                    {
                        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": spec["content"]}}],
                        "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
                    },
                )
        else:
            self._send(404, {"error": {"message": "not found"}})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8089), Handler).serve_forever()
