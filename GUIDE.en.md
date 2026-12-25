# DeepSeek Web Chat as an API — Guide

> This is an **unofficial** way to use the free web chat (`chat.deepseek.com`) as
> an API, not the official paid API (`platform.deepseek.com`).
> This guide is based on the `deepseek-free-api` project, implemented from
> scratch using only the idea (capture a web-chat session, then call the
> internal API) — no code from `sums001/Deepseek-API` was used.

## 1. How it works

```
Browser (regular Chrome, already logged in)
  └─ Session capture via CDP: localStorage.userToken + cookies  →  session/session.json
        └─ Pure-HTTP client (client.py)
             ├─ POST /api/v0/chat_session/create
             ├─ POST /api/v0/chat/create_pow_challenge
             ├─ Solve PoW (pow.py, official WASM in a sandbox)
             └─ POST /api/v0/chat/completion  (SSE)
                  └─ Local OpenAI-compatible server (server.py, 127.0.0.1:18081)
                       └─ OpenCode / OpenAI SDK / curl
```

Three key points:

1. **A human logs in with regular Chrome.** Automated browser windows get stuck
   on repeated captchas.
2. **Proof-of-Work (PoW) is required.** DeepSeekHashV1 is a custom hash, not
   Keccak-256/SHA3-256, so the official WASM from DeepSeek's CDN is run inside
   a wasmtime sandbox.
3. **The session file *is* the account.** `session/session.json` (token +
   cookies) and `session/chrome-copy` (profile copy) must never be shared or
   committed.

## 2. Prerequisites

- Windows 10/11, Python 3.11+, Google Chrome installed
- A DeepSeek account (the free web-chat account is enough)
- Internet connection

## 3. Installation

```powershell
cd deepseek-free-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -q playwright httpx wasmtime
.\.venv\Scripts\python.exe -m playwright install chromium   # diagnostics only
curl.exe -L -o sha3_wasm_bg.wasm https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm
```

If the WASM file is stale, check the DeepSeek frontend bundle for the current
`sha3_wasm_bg.*.wasm` filename and download it again.

## 4. Verify the PoW solver

```powershell
.\.venv\Scripts\python.exe test_pow.py
# target (hash_v1 of prefix+42): ...
# solve -> 42 (expected 42)
# PoW solver OK
```

Builds a synthetic challenge with a known answer (42) and checks that the
solver recovers it.

## 5. Capture a session (the key step)

### 5.1 Log in with regular Chrome

1. Open `https://chat.deepseek.com/` in your usual Chrome and log in.
2. Confirm chat works. If already logged in, leave it as is.

### 5.2 Copy the profile and capture via CDP

```powershell
.\.venv\Scripts\python.exe capture_cdp.py
```

This script:

1. Copies `AppData\Local\Google\Chrome\User Data` to `session/chrome-copy`
   (caches excluded; files locked by the running Chrome are skipped).
2. Launches the real Chrome on the copy with `--remote-debugging-port=9223`.
3. Attaches over CDP, reads `localStorage.userToken` and cookies from the
   `chat.deepseek.com` page, and saves `session/session.json`.

On success:

```text
[cdp] session saved: ...\session\session.json (3 cookies)
```

### 5.3 When capture fails

| Symptom | Fix |
|---|---|
| `No userToken` | Not logged in at copy time. Log in in Chrome, then re-run. |
| `No chat.deepseek.com page` | The copy Chrome may still be loading. Wait for the window, then re-run. |
| robocopy failure (exit 9) | Chrome locked files. If most of the copy exists, re-running `capture_cdp.py` continues. |

Alternative: start Chrome yourself with `--remote-debugging-port=9223`, then run
`.\.venv\Scripts\python.exe capture_cdp.py --attach`.

## 6. Single-chat smoke test

```powershell
.\.venv\Scripts\python.exe chat_once.py "Say hello in one short sentence."
# Hello there!
```

## 7. Start the API server

```powershell
.\.venv\Scripts\python.exe server.py
# DeepSeek Free API on http://127.0.0.1:18081  (session: session/session.json)
```

Endpoints:

| Method | Path | Description |
|---|---|---|
| `GET` | `/healthz` | Health check |
| `GET` | `/v1/models` | Lists `deepseek-chat`, `deepseek-expert` |
| `POST` | `/v1/chat/completions` | Chat (`stream: true` supported) |

Notes:

- Binds `127.0.0.1` by default (do not expose — the server has no auth).
- All requests are serialized (one account, one PoW solver).
- Self-imposed rate limit: 30 requests/minute per IP.
- Pass `thinking` / `search` in the body or `extra_body` (DeepThink / web search).
- Most OpenAI parameters are ignored.

### curl example

```powershell
curl.exe -s -X POST http://127.0.0.1:18081/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Say hi"}]}'
```

### Python (OpenAI SDK) example

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:18081/v1", api_key="unused")
resp = client.chat.completions.create(
    model="deepseek-expert",
    messages=[{"role": "user", "content": "Explain PoW in one paragraph."}],
    extra_body={"thinking": True},
)
print(resp.choices[0].message.content)
```

## 8. Connect to OpenCode

The `deepseek-web` provider is registered in `~/.config/opencode/opencode.json`
(backup: `opencode.json.bak-deepseek-web-20261225`).

```json
"deepseek-web": {
  "name": "DeepSeek Web (free chat, local server 18081)",
  "package": "@opencode/ai/providers/openai-compatible",
  "settings": { "baseURL": "http://127.0.0.1:18081/v1", "apiKey": "unused" },
  "compatibility": { "reasoningField": "reasoning_content" },
  "models": {
    "deepseek-chat":   { "modelID": "deepseek-chat",   "limit": { "context": 32768 } },
    "deepseek-expert": { "modelID": "deepseek-expert", "limit": { "context": 32768 } }
  }
}
```

Steps:

1. Start `server.py`.
2. Restart OpenCode.
3. Pick `deepseek-web` → `deepseek-chat` / `deepseek-expert` as the model.

## 9. Session expiry and re-capture

- Sessions are usually valid for a few hours.
- On `502`/`503` failures, re-run `capture_cdp.py`.
- Keep a logged-in `chat.deepseek.com` tab open so the copy picks up fresh state.

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Captchas repeat in the automation window | Automation is detected. Use `capture_cdp.py` (regular Chrome copy). |
| `PoW solver returned no answer` | Expired challenge or stale WASM. Retry; update the WASM if needed. |
| `DeepSeek API error` (401 family) | Token expired. Re-run `capture_cdp.py`. |
| `202` / `x-amzn-waf-action: challenge` | WAF cookie expired. Refresh chat in Chrome, then re-capture. |
| Server exits immediately | Background-run timeout. Run it directly in a terminal. |
| Slow responses | PoW solving + serialization. Reduce concurrent requests. |

## 11. Security and terms of service

- **Unofficial project.** Automating the consumer web UI may violate DeepSeek's
  terms, with account restriction/ban risk. Prefer a dedicated account.
- `session/` contains tokens, cookies, and a profile copy. Never back it up,
  share it, or commit it to Git.
- Binding the server to `0.0.0.0` lets anyone on the network chat as you.
- Exceeding the free web chat's own quota/rate limits may get the account
  restricted. Avoid excessive automated requests.

## 12. File layout

| File | Role |
|---|---|
| `capture_cdp.py` | Copy the logged-in Chrome profile and capture a session via CDP |
| `auth.py` | (Reference only) Playwright automation login — blocked by captchas |
| `client.py` | Pure-HTTP client (session / PoW / completion / SSE parsing) |
| `pow.py` | PoW solver (official WASM + wasmtime) |
| `server.py` | OpenAI-compatible local server (stdlib only) |
| `chat_once.py` | Single-chat smoke test |
| `test_pow.py` | PoW solver verification |
| `sha3_wasm_bg.wasm` | DeepSeek official CDN PoW module (downloaded) |
