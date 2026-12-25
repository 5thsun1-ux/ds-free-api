# DeepSeek 網頁聊天作為 API 的指南

> 這是將**免費網頁聊天（`chat.deepseek.com`）當作 API 使用**的非官方方法，
> 而不是官方付費 API（`platform.deepseek.com`）。
> 本指南基於自研的 `deepseek-free-api` 專案編寫，**完全沒有使用
> `sums001/Deepseek-API` 的程式碼**，僅借鑑其思路（擷取網頁聊天會話 → 呼叫內部 API）。

## 1. 工作原理

```
瀏覽器（一般 Chrome，已登入）
  └─ 透過 CDP 擷取會話：localStorage.userToken + Cookie  →  session/session.json
        └─ 純 HTTP 用戶端 (client.py)
             ├─ POST /api/v0/chat_session/create
             ├─ POST /api/v0/chat/create_pow_challenge
             ├─ 解 PoW (pow.py，在沙箱中執行官方 WASM)
             └─ POST /api/v0/chat/completion  (SSE)
                  └─ 本地 OpenAI 相容伺服器 (server.py，127.0.0.1:18081)
                       └─ OpenCode / OpenAI SDK / curl
```

三個關鍵點：

1. **由人用一般 Chrome 登入。** Playwright 自動化視窗會反覆觸發驗證碼。
2. **需要 Proof-of-Work（PoW）。** DeepSeekHashV1 不是 Keccak-256 / SHA3-256，
   而是自訂雜湊，因此在 wasmtime 沙箱中執行 DeepSeek 官方 CDN 的 WASM。
3. **會話檔案本身就是帳號。** `session/session.json`（權杖 + Cookie）和
   `session/chrome-copy`（設定檔副本）嚴禁分享或提交到 Git。

## 2. 事前準備

- Windows 10/11、Python 3.11+、已安裝 Google Chrome
- DeepSeek 帳號（免費網頁聊天帳號即可）
- 可上網

## 3. 安裝

```powershell
cd deepseek-free-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -q playwright httpx wasmtime
.\.venv\Scripts\python.exe -m playwright install chromium   # 僅用於診斷，擷取時不需要
curl.exe -L -o sha3_wasm_bg.wasm https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm
```

如果 WASM 檔案過期，請在 DeepSeek 前端套件中確認目前的
`sha3_wasm_bg.*.wasm` 檔名後重新下載。

## 4. 驗證 PoW 求解器

```powershell
.\.venv\Scripts\python.exe test_pow.py
# target (hash_v1 of prefix+42): ...
# solve -> 42 (expected 42)
# PoW solver OK
```

建立一個已知答案（42）的合成挑戰，確認求解器能還原它。

## 5. 擷取會話（關鍵步驟）

### 5.1 用一般 Chrome 登入

1. 用平常使用的 Chrome 開啟 `https://chat.deepseek.com/` 並登入。
2. 確認可以聊天。如果已經登入，保持原樣即可。

### 5.2 複製設定檔並透過 CDP 擷取

```powershell
.\.venv\Scripts\python.exe capture_cdp.py
```

此腳本會：

1. 將 `AppData\Local\Google\Chrome\User Data` 複製到 `session/chrome-copy`
   （排除快取；執行中的 Chrome 鎖定的檔案會被跳過）。
2. 用副本以 `--remote-debugging-port=9223` 啟動真正的 Chrome。
3. 透過 CDP 連接，讀取 `chat.deepseek.com` 頁面的 `localStorage.userToken`
   和 Cookie，存到 `session/session.json`。

成功時：

```text
[cdp] session saved: ...\session\session.json (3 cookies)
```

### 5.3 擷取失敗時

| 現象 | 解決方法 |
|---|---|
| `No userToken` | 複製時尚未登入。在 Chrome 中登入後重新執行 |
| `No chat.deepseek.com page` | 副本 Chrome 可能還在載入。等視窗出現後再執行 |
| robocopy 失敗（exit 9） | Chrome 鎖定了檔案。若大部分已複製，重新執行 `capture_cdp.py` 即可繼續 |

替代方案：自行用 `--remote-debugging-port=9223` 啟動 Chrome，然後執行
`.\.venv\Scripts\python.exe capture_cdp.py --attach`。

## 6. 單次聊天測試

```powershell
.\.venv\Scripts\python.exe chat_once.py "Say hello in one short sentence."
# Hello there!
```

## 7. 啟動 API 伺服器

```powershell
.\.venv\Scripts\python.exe server.py
# DeepSeek Free API on http://127.0.0.1:18081  (session: session/session.json)
```

端點：

| 方法 | 路徑 | 說明 |
|---|---|---|
| `GET` | `/healthz` | 健康檢查 |
| `GET` | `/v1/models` | 列出 `deepseek-chat`、`deepseek-expert` |
| `POST` | `/v1/chat/completions` | 聊天（支援 `stream: true`） |

特點：

- 預設綁定 `127.0.0.1`（禁止對外暴露 — 伺服器本身沒有鑑權）。
- 所有請求序列化（一個帳號 + 一個 PoW 求解器）。
- 自設限流：每個 IP 每分鐘 30 次。
- `thinking` / `search` 可透過請求主體或 `extra_body` 傳入（DeepThink / 網頁搜尋）。
- `temperature` 等 OpenAI 參數大多會被忽略。

### curl 範例

```powershell
curl.exe -s -X POST http://127.0.0.1:18081/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Say hi"}]}'
```

### Python（OpenAI SDK）範例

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

## 8. 連接 OpenCode

`~/.config/opencode/opencode.json` 中已註冊 `deepseek-web` 提供商
（設定備份：`opencode.json.bak-deepseek-web-20261225`）。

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

使用順序：

1. 啟動 `server.py`。
2. 重新啟動 OpenCode。
3. 在模型選擇中選 `deepseek-web` → `deepseek-chat` / `deepseek-expert`。

## 9. 會話過期與重新擷取

- 會話通常有效數小時。
- 出現 `502` / `503` 時，重新執行 `capture_cdp.py`。
- 保持一個已登入的 `chat.deepseek.com` 分頁開啟，副本才能拿到最新登入狀態。

## 10. 故障排除

| 現象 | 原因 / 解決方法 |
|---|---|
| 自動化視窗中驗證碼反覆出現 | 自動化被偵測。改用 `capture_cdp.py`（一般 Chrome 副本） |
| `PoW solver returned no answer` | 挑戰過期或 WASM 過舊。重試；必要時更新 WASM |
| `DeepSeek API error`（401 類） | 權杖過期。重新執行 `capture_cdp.py` |
| `202` / `x-amzn-waf-action: challenge` | WAF Cookie 過期。在 Chrome 中重新整理聊天後再擷取 |
| 伺服器立即退出 | 後台執行逾時。在終端機中直接執行 |
| 回應很慢 | PoW 求解 + 序列化。減少並行請求 |

## 11. 安全與服務條款注意事項

- **非官方專案。** 自動化消費者網頁介面可能違反 DeepSeek 條款，存在帳號
  限制 / 封禁風險。建議使用專用帳號。
- `session/` 資料夾包含權杖、Cookie 和設定檔副本。禁止備份、分享、提交到 Git。
- 將伺服器綁定到 `0.0.0.0` 時，同一網路的任何人都能以你的帳號聊天。
- 超過免費網頁聊天的配額 / 速率限制可能導致帳號被限制。避免過度自動請求。

## 12. 檔案構成

| 檔案 | 作用 |
|---|---|
| `capture_cdp.py` | 複製已登入的 Chrome 設定檔並透過 CDP 擷取會話 |
| `auth.py` | （僅供參考）Playwright 自動化登入 — 會被驗證碼攔截 |
| `client.py` | 純 HTTP 用戶端（會話 / PoW / 完成 / SSE 解析） |
| `pow.py` | PoW 求解器（官方 WASM + wasmtime） |
| `server.py` | OpenAI 相容本地伺服器（僅標準函式庫） |
| `chat_once.py` | 單次聊天的冒煙測試 |
| `test_pow.py` | PoW 求解器驗證 |
| `sha3_wasm_bg.wasm` | DeepSeek 官方 CDN 的 PoW 模組（下載） |
