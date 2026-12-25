# DeepSeek 网页聊天作为 API 的指南

> 这是把 **免费网页聊天（`chat.deepseek.com`）当作 API 使用** 的非官方方法，
> 而不是官方付费 API（`platform.deepseek.com`）。
> 本指南基于自研的 `deepseek-free-api` 项目编写，**完全没有使用
> `sums001/Deepseek-API` 的代码**，仅借鉴了其思路（捕获网页聊天会话 → 调用内部 API）。

## 1. 工作原理

```
浏览器（普通 Chrome，已登录）
  └─ 通过 CDP 捕获会话：localStorage.userToken + Cookie  →  session/session.json
        └─ 纯 HTTP 客户端 (client.py)
             ├─ POST /api/v0/chat_session/create
             ├─ POST /api/v0/chat/create_pow_challenge
             ├─ 解决 PoW (pow.py，在沙箱中运行官方 WASM)
             └─ POST /api/v0/chat/completion  (SSE)
                  └─ 本地 OpenAI 兼容服务器 (server.py，127.0.0.1:18081)
                       └─ OpenCode / OpenAI SDK / curl
```

三个关键点：

1. **由人用普通 Chrome 登录。** Playwright 自动化窗口会反复触发验证码。
2. **需要 Proof-of-Work（PoW）。** DeepSeekHashV1 不是 Keccak-256 / SHA3-256，
   而是自定义哈希，因此在 wasmtime 沙箱中运行 DeepSeek 官方 CDN 的 WASM。
3. **会话文件就是账号本身。** `session/session.json`（令牌 + Cookie）和
   `session/chrome-copy`（配置文件副本）严禁分享或提交到 Git。

## 2. 环境要求

- Windows 10/11、Python 3.11+、已安装 Google Chrome
- DeepSeek 账号（免费网页聊天账号即可）
- 可联网

## 3. 安装

```powershell
cd deepseek-free-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -q playwright httpx wasmtime
.\.venv\Scripts\python.exe -m playwright install chromium   # 仅用于诊断，捕获时不需要
curl.exe -L -o sha3_wasm_bg.wasm https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm
```

如果 WASM 文件过期，请在 DeepSeek 前端包中确认当前
`sha3_wasm_bg.*.wasm` 文件名后重新下载。

## 4. 验证 PoW 求解器

```powershell
.\.venv\Scripts\python.exe test_pow.py
# target (hash_v1 of prefix+42): ...
# solve -> 42 (expected 42)
# PoW solver OK
```

构造一个已知答案（42）的合成挑战，确认求解器能恢复它。

## 5. 捕获会话（关键步骤）

### 5.1 用普通 Chrome 登录

1. 用平时使用的 Chrome 打开 `https://chat.deepseek.com/` 并登录。
2. 确认可以聊天。如果已经登录，保持原样即可。

### 5.2 复制配置文件并通过 CDP 捕获

```powershell
.\.venv\Scripts\python.exe capture_cdp.py
```

该脚本会：

1. 将 `AppData\Local\Google\Chrome\User Data` 复制到 `session/chrome-copy`
   （排除缓存；运行中的 Chrome 锁定的文件会被跳过）。
2. 用副本以 `--remote-debugging-port=9223` 启动真正的 Chrome。
3. 通过 CDP 连接，读取 `chat.deepseek.com` 页面的 `localStorage.userToken`
   和 Cookie，保存到 `session/session.json`。

成功时：

```text
[cdp] session saved: ...\session\session.json (3 cookies)
```

### 5.3 捕获失败时

| 现象 | 解决方法 |
|---|---|
| `No userToken` | 复制时尚未登录。在 Chrome 中登录后重新运行 |
| `No chat.deepseek.com page` | 副本 Chrome 可能还在加载。等窗口出现后再运行 |
| robocopy 失败（exit 9） | Chrome 锁定了文件。若大部分已复制，重新运行 `capture_cdp.py` 即可继续 |

备选方案：自行用 `--remote-debugging-port=9223` 启动 Chrome，然后运行
`.\.venv\Scripts\python.exe capture_cdp.py --attach`。

## 6. 单次聊天测试

```powershell
.\.venv\Scripts\python.exe chat_once.py "Say hello in one short sentence."
# Hello there!
```

## 7. 启动 API 服务器

```powershell
.\.venv\Scripts\python.exe server.py
# DeepSeek Free API on http://127.0.0.1:18081  (session: session/session.json)
```

端点：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/healthz` | 健康检查 |
| `GET` | `/v1/models` | 列出 `deepseek-chat`、`deepseek-expert` |
| `POST` | `/v1/chat/completions` | 聊天（支持 `stream: true`） |

特点：

- 默认绑定 `127.0.0.1`（禁止对外暴露 — 服务器本身没有鉴权）。
- 所有请求串行化（一个账号 + 一个 PoW 求解器）。
- 自设限流：每个 IP 每分钟 30 次。
- `thinking` / `search` 可通过请求体或 `extra_body` 传入（DeepThink / 网页搜索）。
- `temperature` 等 OpenAI 参数大多会被忽略。

### curl 示例

```powershell
curl.exe -s -X POST http://127.0.0.1:18081/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Say hi"}]}'
```

### Python（OpenAI SDK）示例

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

## 8. 连接 OpenCode

`~/.config/opencode/opencode.json` 中已注册 `deepseek-web` 提供商
（配置备份：`opencode.json.bak-deepseek-web-20261225`）。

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

使用顺序：

1. 启动 `server.py`。
2. 重启 OpenCode。
3. 在模型选择中选 `deepseek-web` → `deepseek-chat` / `deepseek-expert`。

## 9. 会话过期与重新捕获

- 会话通常有效数小时。
- 出现 `502` / `503` 时，重新运行 `capture_cdp.py`。
- 保持一个已登录的 `chat.deepseek.com` 标签页打开，副本才能拿到最新登录状态。

## 10. 故障排除

| 现象 | 原因 / 解决方法 |
|---|---|
| 自动化窗口中验证码反复出现 | 自动化被检测。改用 `capture_cdp.py`（普通 Chrome 副本） |
| `PoW solver returned no answer` | 挑战过期或 WASM 过旧。重试；必要时更新 WASM |
| `DeepSeek API error`（401 类） | 令牌过期。重新运行 `capture_cdp.py` |
| `202` / `x-amzn-waf-action: challenge` | WAF Cookie 过期。在 Chrome 中刷新聊天后重新捕获 |
| 服务器立即退出 | 后台运行超时。在终端中直接运行 |
| 响应很慢 | PoW 求解 + 串行化。减少并发请求 |

## 11. 安全与服务条款注意事项

- **非官方项目。** 自动化消费者网页界面可能违反 DeepSeek 条款，存在账号
  限制 / 封禁风险。建议使用专用账号。
- `session/` 文件夹包含令牌、Cookie 和配置文件副本。禁止备份、分享、提交到 Git。
- 将服务器绑定到 `0.0.0.0` 时，同一网络的任何人都能以你的账号聊天。
- 超过免费网页聊天的配额 / 速率限制可能导致账号被限制。避免过度自动请求。

## 12. 文件构成

| 文件 | 作用 |
|---|---|
| `capture_cdp.py` | 复制已登录的 Chrome 配置文件并通过 CDP 捕获会话 |
| `auth.py` | （仅供参考）Playwright 自动化登录 — 会被验证码拦截 |
| `client.py` | 纯 HTTP 客户端（会话 / PoW / 完成 / SSE 解析） |
| `pow.py` | PoW 求解器（官方 WASM + wasmtime） |
| `server.py` | OpenAI 兼容本地服务器（仅标准库） |
| `chat_once.py` | 单次聊天的冒烟测试 |
| `test_pow.py` | PoW 求解器验证 |
| `sha3_wasm_bg.wasm` | DeepSeek 官方 CDN 的 PoW 模块（下载） |
