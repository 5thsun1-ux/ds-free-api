# DeepSeek 웹 채팅을 API로 쓰는 가이드

> DeepSeek의 공식 API(`platform.deepseek.com`, 유료)가 아니라, **무료 웹 채팅
> (`chat.deepseek.com`)을 내부 API로 호출**하는 비공식 방식입니다.
> 이 가이드는 `sums001/Deepseek-API` 저장소의 코드를 전혀 사용하지 않고,
> 아이디어만 참고해 직접 구현한 `deepseek-free-api` 프로젝트 기준으로 작성했습니다.

## 1. 개요 — 어떻게 동작하나

```
브라우저(일반 Chrome, 이미 로그인)
  └─ CDP로 세션 캡처: localStorage.userToken + 쿠키  →  session/session.json
        └─ 순수 HTTP 클라이언트 (client.py)
             ├─ POST /api/v0/chat_session/create
             ├─ POST /api/v0/chat/create_pow_challenge
             ├─ PoW 풀이 (pow.py, 공식 WASM 샌드박스)
             └─ POST /api/v0/chat/completion  (SSE)
                  └─ 로컬 OpenAI 호환 서버 (server.py, 127.0.0.1:18081)
                       └─ OpenCode / OpenAI SDK / curl
```

핵심 포인트 세 가지:

1. **로그인은 사람이 일반 Chrome으로** 합니다. Playwright 자동화 창으로는 캡차가
   반복돼 막힙니다.
2. **PoW(Proof-of-Work)** 가 필요합니다. DeepSeekHashV1은 Keccak-256/SHA3-256이
   아닌 커스텀 해시라, DeepSeek 공식 CDN의 WASM을 wasmtime 샌드박스에서 실행합니다.
3. **세션 파일이 곧 계정입니다.** `session/session.json`(토큰+쿠키)과
   `session/chrome-copy`(프로필 복사본)는 공유·커밋 금지입니다.

## 2. 사전 준비

- Windows 10/11, Python 3.11+, Google Chrome 설치
- DeepSeek 계정 (무료 웹 채팅 계정으로 충분)
- 인터넷 연결

## 3. 설치

```powershell
cd deepseek-free-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -q playwright httpx wasmtime
.\.venv\Scripts\python.exe -m playwright install chromium   # 진단용, 캡처에는 불필요
curl.exe -L -o sha3_wasm_bg.wasm https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm
```

WASM 파일이 최신이 아닐 경우, DeepSeek 프론트엔드 번들에서
`sha3_wasm_bg.*.wasm` 파일명을 확인해 다시 받아야 합니다.

## 4. PoW 풀이기 검증

```powershell
.\.venv\Scripts\python.exe test_pow.py
# target (hash_v1 of prefix+42): ...
# solve -> 42 (expected 42)
# PoW solver OK
```

합성 챌린지에 알려진 정답(42)을 넣고 풀이기가 복원하는지 확인합니다.

## 5. 세션 확보 (핵심 단계)

### 5.1 일반 Chrome에서 로그인

1. 평소 쓰는 Chrome으로 `https://chat.deepseek.com/`을 열고 로그인합니다.
2. 채팅이 되는 것을 확인합니다. (이미 로그인 상태면 그대로 두세요.)

### 5.2 프로필 복사 + CDP 캡처

```powershell
.\.venv\Scripts\python.exe capture_cdp.py
```

이 스크립트는 다음을 합니다:

1. `AppData\Local\Google\Chrome\User Data`를 `session/chrome-copy`로 복사합니다
   (캐시 제외, 실행 중인 Chrome에 잠긴 파일은 건너뜀).
2. 복사본으로 실제 Chrome을 `--remote-debugging-port=9223`로 띄웁니다.
3. CDP로 붙어 `chat.deepseek.com` 페이지의 `localStorage.userToken`과 쿠키를 읽어
   `session/session.json`에 저장합니다.

성공 시:

```text
[cdp] session saved: ...\session\session.json (3 cookies)
```

### 5.3 캡처가 실패할 때

| 증상 | 대처 |
|---|---|
| `No userToken` | 복사 시점에 로그인 상태가 아니었음. Chrome에서 로그인 후 다시 실행 |
| `No chat.deepseek.com page` | 복사본 Chrome이 로딩 중일 수 있음. 창이 뜰 때까지 기다렸다 재실행 |
| robocopy 실패 (exit 9) | Chrome이 파일을 잠근 것. 복사본이 대부분 있으면 `capture_cdp.py` 재실행으로 계속됨 |

대안: Chrome을 `--remote-debugging-port=9223`로 직접 띄운 뒤
`.\.venv\Scripts\python.exe capture_cdp.py --attach`로 붙습니다.

## 6. 단발 채팅 테스트

```powershell
.\.venv\Scripts\python.exe chat_once.py "Say hello in one short sentence."
# Hello there!
```

## 7. API 서버 가동

```powershell
.\.venv\Scripts\python.exe server.py
# DeepSeek Free API on http://127.0.0.1:18081  (session: session/session.json)
```

엔드포인트:

| Method | Path | 설명 |
|---|---|---|
| `GET` | `/healthz` | 상태 확인 |
| `GET` | `/v1/models` | `deepseek-chat`, `deepseek-expert` 목록 |
| `POST` | `/v1/chat/completions` | 채팅 (`stream: true` 지원) |

특징:

- 기본 바인딩 `127.0.0.1` (외부 노출 금지 — 서버 자체 인증 없음).
- 모든 요청은 직렬화됩니다 (계정 1개 + PoW 풀이기 1개).
- IP당 분당 30회 자체 레이트리밋.
- `thinking` / `search`는 본문 또는 `extra_body`로 전달 (DeepThink / 웹 검색).
- `temperature` 등 OpenAI 파라미터는 대부분 무시됩니다.

### curl 예시

```powershell
curl.exe -s -X POST http://127.0.0.1:18081/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Say hi"}]}'
```

### Python (OpenAI SDK) 예시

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

## 8. OpenCode 연결

`~/.config/opencode/opencode.json`에 다음 프로바이더가 등록되어 있습니다
(설정 백업: `opencode.json.bak-deepseek-web-20261225`).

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

사용 순서:

1. `server.py` 실행
2. OpenCode 재시작
3. 모델 선택에서 `deepseek-web` → `deepseek-chat` / `deepseek-expert` 선택

## 9. 세션 만료와 재캡처

- 세션은 보통 수 시간 동안 유효합니다.
- 요청이 `502`/`503`으로 실패하면 `capture_cdp.py`를 다시 실행하세요.
- 로그인된 Chrome 탭이 열려 있어야 복사본에 최신 로그인 상태가 잡힙니다.

## 10. 문제 해결

| 증상 | 원인 / 대처 |
|---|---|
| 자동화 창에서 캡차 반복 | Playwright 창은 탐지됨. `capture_cdp.py` (일반 Chrome 복사본) 사용 |
| `PoW solver returned no answer` | 챌린지 만료 또는 WASM 오래됨. 재시도, WASM 최신화 |
| `DeepSeek API error` (401 계열) | 토큰 만료. `capture_cdp.py` 재실행 |
| `202` / `x-amzn-waf-action: challenge` | WAF 쿠키 만료. Chrome에서 채팅을 한 번 새로고침한 뒤 재캡처 |
| 서버가 바로 종료됨 | 백그라운드 실행 시 타임아웃. 터미널에서 직접 실행 |
| 응답이 느림 | PoW 풀이 + 직렬화 때문. 동시 요청을 줄이세요 |

## 11. 보안 · 약관 주의

- **비공식 프로젝트**입니다. DeepSeek 약관(소비자 웹 UI 자동화)과 충돌할 수 있고,
  계정 제한·차단 위험이 있습니다. 전용 계정 사용을 권합니다.
- `session/` 폴더는 토큰·쿠키·프로필 복사본을 포함합니다. 백업·공유·Git 커밋 금지.
- 서버를 `0.0.0.0`으로 열면 같은 네트워크 누구나 당신의 계정으로 채팅할 수 있습니다.
- 무료 웹 채팅의 자체 쿼터/레이트리밋을 초과하면 계정이 제한될 수 있습니다.
  과도한 자동 요청은 피하세요.

## 12. 파일 구성

| 파일 | 역할 |
|---|---|
| `capture_cdp.py` | 로그인된 Chrome 프로필 복사 + CDP 세션 캡처 |
| `auth.py` | (참고용) Playwright 자동화 로그인 — 캡차로 막혀 미사용 |
| `client.py` | 순수 HTTP 클라이언트 (세션/PoW/완성/SSE 파싱) |
| `pow.py` | PoW 풀이기 (공식 WASM + wasmtime) |
| `server.py` | OpenAI 호환 로컬 서버 (stdlib 전용) |
| `chat_once.py` | 단발 채팅 스모크 테스트 |
| `test_pow.py` | PoW 풀이기 검증 |
| `sha3_wasm_bg.wasm` | DeepSeek 공식 CDN PoW 모듈 (다운로드) |
