# DeepSeek Free API (own implementation)

`sums001/Deepseek-API`의 **코드는 전혀 사용하지 않았습니다.** 아이디어(웹 채팅 세션
캡처 → 내부 API + PoW)만 참고해 새로 구현했습니다.

**Guide / ガイド / 指南：** [한국어](GUIDE.md) · [English](GUIDE.en.md) · [日本語](GUIDE.ja.md) · [简体中文](GUIDE.zh-CN.md) · [繁體中文](GUIDE.zh-TW.md)

## 검증된 동작

- PoW 풀이: 공식 CDN WASM(`sha3_wasm_bg.7b9ca65ddd.wasm`)을 wasmtime 샌드박스에서
  실행. 합성 챌린지로 정답 복원 검증 완료 (`test_pow.py`).
- 세션 캡처: 자동화 창이 아니라 **이미 로그인된 일반 Chrome 프로필의 복사본**을
  CDP로 붙어 `localStorage.userToken` + 쿠키를 가져옴 (`capture_cdp.py`).
- 채팅: `chat_once.py`로 실제 DeepSeek 응답 수신 확인 (영어·한국어).

## 사용법

```powershell
.venv\Scripts\python.exe test_pow.py        # PoW 검증
.venv\Scripts\python.exe capture_cdp.py     # 로그인된 Chrome 프로필에서 세션 캡처
.venv\Scripts\python.exe chat_once.py "Hello"
.venv\Scripts\python.exe server.py          # OpenAI 호환 서버 http://127.0.0.1:18081/v1
```

## OpenCode 연결

`~/.config/opencode/opencode.json`에 `deepseek-web` 프로바이더가 등록되어 있습니다
(`deepseek-chat`, `deepseek-expert` · baseURL `http://127.0.0.1:18081/v1`).
서버를 먼저 실행한 뒤 OpenCode를 다시 시작하고 모델을 선택하세요. 세션이
만료되면 `capture_cdp.py`를 다시 실행합니다.

세션이 없거나 만료되면 `capture_cdp.py`를 다시 실행하세요. `session/` 폴더는
토큰·쿠키·프로필 복사본을 포함하므로 공유/커밋 금지.

## 주의

- 비공식 역공학 클라이언트입니다. DeepSeek 약관 위반 소지, 계정 제한, 내부 API
  변경 시 동작 중단이 가능합니다.
- 자동화 브라우저(Playwright `channel=chrome` 포함)로는 로그인이 캡차에서 막힙니다.
  그래서 일반 Chrome 프로필 복사 + CDP 방식을 씁니다.
- DeepSeekHashV1은 Keccak-256/SHA3-256이 아닌 커스텀 해시라 순수 Python 재구현은
  불가능하고 공식 WASM을 사용합니다.
