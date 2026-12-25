"""Pure-HTTP DeepSeek chat client (own implementation).

Flow per request: create chat session -> PoW challenge -> solve (pow.py) ->
POST /api/v0/chat/completion with ``x-ds-pow-response`` -> parse SSE patches
into (kind, text) fragments, where kind is ``RESPONSE`` or ``THINK``.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Iterator

import httpx

from auth import get_session
from pow import WasmPow, make_pow_header

BASE = "https://chat.deepseek.com"
RESPONSE = "RESPONSE"
THINK = "THINK"


class DeepSeekClient:
    def __init__(self, session: dict | None = None):
        self.session = session or get_session()
        self._pow = WasmPow()
        self._http = httpx.Client(
            base_url=BASE,
            headers=self._headers(),
            cookies=self.session.get("cookies", {}),
            timeout=httpx.Timeout(120.0, read=300.0),
        )

    def _headers(self) -> dict:
        return {
            "authorization": f"Bearer {self.session['token']}",
            "accept": "*/*",
            "content-type": "application/json",
            "user-agent": self.session.get("user_agent") or "Mozilla/5.0",
            "origin": BASE,
            "referer": BASE + "/",
            "x-app-version": "2.0.0",
            "x-client-version": "2.0.0",
            "x-client-platform": "web",
            "x-client-locale": "en_US",
            "x-client-bundle-id": "com.deepseek.chat",
            "x-client-timezone-offset": str(int(datetime.now().astimezone().utcoffset().total_seconds())),
        }

    def _post(self, path: str, body: dict) -> dict:
        r = self._http.post(path, json=body)
        r.raise_for_status()
        data = r.json()
        if data.get("code") != 0:
            raise RuntimeError(f"DeepSeek API error: {data.get('msg') or data}")
        biz = data.get("data", {}).get("biz_data")
        if biz is None:
            raise RuntimeError(f"Unexpected response shape: {data}")
        return biz

    def create_session(self) -> str:
        return self._post("/api/v0/chat_session/create", {})["chat_session"]["id"]

    def _pow_header(self) -> str:
        challenge = self._post(
            "/api/v0/chat/create_pow_challenge",
            {"target_path": "/api/v0/chat/completion"},
        )["challenge"]
        prefix = f"{challenge['salt']}_{challenge['expire_at']}_"
        answer = self._pow.solve(challenge["challenge"], prefix, challenge["difficulty"])
        if answer is None:
            raise RuntimeError("PoW solver returned no answer (challenge expired?)")
        return make_pow_header(challenge, answer)

    def stream_events(self, prompt: str, model_type: str = "default",
                      thinking: bool = False, search: bool = False) -> Iterator[tuple[str, str]]:
        """Yield (kind, text) fragments for one prompt in a fresh chat session."""
        session_id = self.create_session()
        body = {
            "chat_session_id": session_id,
            "parent_message_id": None,
            "prompt": prompt,
            "ref_file_ids": [],
            "thinking_enabled": thinking,
            "search_enabled": search,
            "action": None,
            "preempt": False,
            "model_type": model_type,
        }
        headers = {"x-ds-pow-response": self._pow_header()}
        with self._http.stream("POST", "/api/v0/chat/completion", json=body, headers=headers) as resp:
            resp.raise_for_status()
            yield from parse_sse(resp.iter_lines())

    def chat(self, prompt: str, **kwargs) -> str:
        return "".join(text for kind, text in self.stream_events(prompt, **kwargs)
                       if kind == RESPONSE)

    def close(self) -> None:
        self._http.close()


def parse_sse(lines) -> Iterator[tuple[str, str]]:
    """Parse DeepSeek's patch-dialect SSE stream into (kind, text) deltas."""
    frag_types: list[str] = []
    active_path: str | None = None

    def add_fragments(frags):
        for frag in frags or []:
            if isinstance(frag, dict):
                frag_types.append(frag.get("type") or RESPONSE)
                if isinstance(frag.get("content"), str) and frag["content"]:
                    yield frag_types[-1], frag["content"]

    def type_at(path: str) -> str:
        try:
            return frag_types[int(path.split("/")[-2])]
        except (ValueError, IndexError):
            return frag_types[-1] if frag_types else RESPONSE

    def apply(path: str, op, value):
        if op == "BATCH" and isinstance(value, list):
            for sub in value:
                if isinstance(sub, dict) and "p" in sub:
                    yield from apply(f"{path}/{sub['p']}", sub.get("o"), sub.get("v"))
        elif path.endswith("fragments") and isinstance(value, list):
            yield from add_fragments(value)
        elif path.endswith("/content") and isinstance(value, str) and op in (None, "APPEND"):
            yield type_at(path), value

    for line in lines:
        if not line or not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except json.JSONDecodeError:
            continue
        value = obj.get("v")
        if isinstance(value, dict) and "response" in value:
            yield from add_fragments(value["response"].get("fragments"))
            active_path = "response/fragments/-1/content"
            continue
        if "p" in obj:
            active_path = obj["p"]
            yield from apply(active_path, obj.get("o"), value)
            continue
        if active_path:
            yield from apply(active_path, None, value)
