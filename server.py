#!/usr/bin/env python3
"""OpenAI-compatible local server over the free DeepSeek web chat.

Stdlib only (no FastAPI). Serves:

    GET  /healthz
    GET  /v1/models
    POST /v1/chat/completions        (stream=true supported)

    .venv\\Scripts\\python.exe server.py          # http://127.0.0.1:18081

The session is loaded from ``session/session.json`` (captured with
``capture_cdp.py``). Re-run capture_cdp.py when requests start failing.
All upstream calls are serialized: one account, one PoW solver.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from auth import load_session
from client import DeepSeekClient, RESPONSE, THINK

HOST = "127.0.0.1"
PORT = 18081
RATE_LIMIT_PER_MINUTE = 30
MODEL_MAP = {"deepseek-chat": "default", "deepseek-expert": "expert"}
ROLE_LABELS = {"system": "System", "user": "User", "assistant": "Assistant"}

_lock = threading.Lock()
_client: DeepSeekClient | None = None
_hits: dict[str, deque[float]] = defaultdict(deque)


def get_client() -> DeepSeekClient:
    global _client
    if _client is None:
        with _lock:
            if _client is None:
                session = load_session()
                if not session:
                    raise RuntimeError(
                        "No session found. Run: .venv\\Scripts\\python.exe capture_cdp.py")
                _client = DeepSeekClient(session=session)
    return _client


def rate_limited(ip: str) -> bool:
    now, cutoff = time.time(), time.time() - 60.0
    with _lock:
        q = _hits[ip]
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= RATE_LIMIT_PER_MINUTE:
            return True
        q.append(now)
    return False


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                         if isinstance(p, dict) and p.get("type") == "text")
    return ""


def messages_to_prompt(messages: list[dict]) -> str:
    if len(messages) == 1 and messages[0].get("role") == "user":
        return _text_of(messages[0].get("content"))
    lines = [f"{ROLE_LABELS.get(m.get('role', ''), str(m.get('role', '')).capitalize())}: "
             f"{_text_of(m.get('content'))}" for m in messages]
    lines.append("Assistant:")
    return "\n\n".join(lines)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:  # quiet
        pass

    def _send_json(self, status: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str, err_type: str = "server_error") -> None:
        self._send_json(status, {"error": {"message": message, "type": err_type}})

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self._send_json(200, {"status": "ok"})
        elif self.path == "/v1/models":
            now = int(time.time())
            self._send_json(200, {"object": "list", "data": [
                {"id": name, "object": "model", "created": now, "owned_by": "deepseek"}
                for name in MODEL_MAP]})
        else:
            self._error(404, "not found", "invalid_request_error")

    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self._error(404, "not found", "invalid_request_error")
            return
        if rate_limited(self.client_address[0]):
            self._error(429, "Rate limit exceeded (30/min). Retry shortly.", "rate_limit_error")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self._error(400, "invalid JSON body", "invalid_request_error")
            return

        messages = req.get("messages") or []
        if not messages:
            self._error(400, "`messages` must not be empty", "invalid_request_error")
            return
        model = req.get("model") or "deepseek-chat"
        if model not in MODEL_MAP:
            self._error(404, f"model `{model}` does not exist. Available: {', '.join(MODEL_MAP)}",
                        "model_not_found")
            return
        extra = req.get("extra_body") or {}
        thinking = bool(req.get("thinking", extra.get("thinking", False)))
        search = bool(req.get("search", extra.get("search", False)))
        prompt = messages_to_prompt(messages)

        try:
            client = get_client()
        except Exception as exc:
            self._error(503, str(exc), "login_required")
            return

        if req.get("stream"):
            self._stream(client, model, prompt, thinking, search)
            return
        try:
            text, reasoning = [], []
            with _lock:
                for kind, chunk in client.stream_events(
                        prompt, model_type=MODEL_MAP[model], thinking=thinking, search=search):
                    (text if kind == RESPONSE else reasoning).append(chunk)
        except Exception as exc:
            self._error(502, f"DeepSeek request failed: {exc}")
            return
        message = {"role": "assistant", "content": "".join(text)}
        if reasoning:
            message["reasoning_content"] = "".join(reasoning)
        self._send_json(200, {
            "id": "chatcmpl-" + uuid.uuid4().hex,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": max(1, len(prompt) // 4),
                      "completion_tokens": max(1, (len("".join(text)) + len("".join(reasoning))) // 4),
                      "total_tokens": max(1, len(prompt) // 4) + max(1, (len("".join(text)) + len("".join(reasoning))) // 4)},
        })

    def _stream(self, client: DeepSeekClient, model: str, prompt: str,
                thinking: bool, search: bool) -> None:
        cid, created = "chatcmpl-" + uuid.uuid4().hex, int(time.time())

        def frame(delta: dict, finish=None) -> bytes:
            obj = {"id": cid, "object": "chat.completion.chunk", "created": created,
                   "model": model,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            with _lock:
                self.wfile.write(frame({"role": "assistant", "content": ""}))
                for kind, chunk in client.stream_events(
                        prompt, model_type=MODEL_MAP[model], thinking=thinking, search=search):
                    if kind == RESPONSE:
                        self.wfile.write(frame({"content": chunk}))
                    elif kind == THINK:
                        self.wfile.write(frame({"reasoning_content": chunk}))
            self.wfile.write(frame({}, finish="stop"))
            self.wfile.write(b"data: [DONE]\n\n")
        except Exception as exc:
            err = {"error": {"message": f"DeepSeek request failed: {exc}", "type": "server_error"}}
            self.wfile.write(f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")


def main() -> None:
    print(f"DeepSeek Free API on http://{HOST}:{PORT}  (session: session/session.json)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
