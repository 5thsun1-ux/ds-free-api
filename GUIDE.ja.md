# DeepSeek ウェブチャットを API として使うガイド

> DeepSeek の公式 API（`platform.deepseek.com`、有料）ではなく、**無料のウェブ
> チャット（`chat.deepseek.com`）を内部 API として呼び出す**非公式の方法です。
> このガイドは `sums001/Deepseek-API` のコードを一切使わず、アイデアだけを
> 参考に自前で実装した `deepseek-free-api` プロジェクトに基づいて作成しました。

## 1. 仕組み — どう動くのか

```
ブラウザ（通常の Chrome、ログイン済み）
  └─ CDP でセッション取得: localStorage.userToken + Cookie  →  session/session.json
        └─ 純粋 HTTP クライアント (client.py)
             ├─ POST /api/v0/chat_session/create
             ├─ POST /api/v0/chat/create_pow_challenge
             ├─ PoW 解決 (pow.py、公式 WASM をサンドボックスで実行)
             └─ POST /api/v0/chat/completion  (SSE)
                  └─ ローカル OpenAI 互換サーバー (server.py、127.0.0.1:18081)
                       └─ OpenCode / OpenAI SDK / curl
```

重要なポイントは3つです。

1. **ログインは人が通常の Chrome で行います。** Playwright の自動化ウィンドウでは
   キャプチャが繰り返し出て進めません。
2. **Proof-of-Work（PoW）が必要です。** DeepSeekHashV1 は Keccak-256 / SHA3-256
   ではなくカスタムハッシュなので、DeepSeek 公式 CDN の WASM を wasmtime
   サンドボックスで実行します。
3. **セッションファイルそのものがアカウントです。** `session/session.json`
   （トークン＋Cookie）と `session/chrome-copy`（プロファイルのコピー）は
   共有・コミット禁止です。

## 2. 事前準備

- Windows 10/11、Python 3.11+、Google Chrome
- DeepSeek アカウント（無料のウェブチャット用で十分）
- インターネット接続

## 3. インストール

```powershell
cd deepseek-free-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -q playwright httpx wasmtime
.\.venv\Scripts\python.exe -m playwright install chromium   # 診断用、取得には不要
curl.exe -L -o sha3_wasm_bg.wasm https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm
```

WASM ファイルが古くなった場合は、DeepSeek フロントエンドのバンドルから
`sha3_wasm_bg.*.wasm` の最新ファイル名を確認して再ダウンロードしてください。

## 4. PoW ソルバーの検証

```powershell
.\.venv\Scripts\python.exe test_pow.py
# target (hash_v1 of prefix+42): ...
# solve -> 42 (expected 42)
# PoW solver OK
```

既知の答え（42）を持つ合成チャレンジを作り、ソルバーが復元できるか確認します。

## 5. セッションの取得（最重要ステップ）

### 5.1 通常の Chrome でログイン

1. 普段使っている Chrome で `https://chat.deepseek.com/` を開き、ログインします。
2. チャットができることを確認してください。すでにログイン済みならそのままにします。

### 5.2 プロファイルのコピーと CDP 取得

```powershell
.\.venv\Scripts\python.exe capture_cdp.py
```

このスクリプトは次を行います。

1. `AppData\Local\Google\Chrome\User Data` を `session/chrome-copy` にコピーします
   （キャッシュ除外、実行中の Chrome にロックされたファイルはスキップ）。
2. コピーを使って実 Chrome を `--remote-debugging-port=9223` で起動します。
3. CDP で接続し、`chat.deepseek.com` ページの `localStorage.userToken` と Cookie
   を読み取って `session/session.json` に保存します。

成功時：

```text
[cdp] session saved: ...\session\session.json (3 cookies)
```

### 5.3 取得が失敗するとき

| 症状 | 対処 |
|---|---|
| `No userToken` | コピー時点で未ログイン。Chrome でログインしてから再実行 |
| `No chat.deepseek.com page` | コピー版 Chrome がまだ読み込み中かもしれない。ウィンドウが出るまで待って再実行 |
| robocopy 失敗（exit 9） | Chrome がファイルをロックしている。コピーが大半できていれば `capture_cdp.py` の再実行で続行される |

別法：Chrome を `--remote-debugging-port=9223` で直接起動したあと
`.\.venv\Scripts\python.exe capture_cdp.py --attach` で接続します。

## 6. 単発チャットテスト

```powershell
.\.venv\Scripts\python.exe chat_once.py "Say hello in one short sentence."
# Hello there!
```

## 7. API サーバーの起動

```powershell
.\.venv\Scripts\python.exe server.py
# DeepSeek Free API on http://127.0.0.1:18081  (session: session/session.json)
```

エンドポイント：

| Method | Path | 説明 |
|---|---|---|
| `GET` | `/healthz` | ヘルスチェック |
| `GET` | `/v1/models` | `deepseek-chat`、`deepseek-expert` の一覧 |
| `POST` | `/v1/chat/completions` | チャット（`stream: true` 対応） |

特徴：

- デフォルトで `127.0.0.1` にバインド（外部公開禁止 — サーバー自体に認証なし）。
- すべてのリクエストは直列化されます（アカウント 1 つ + PoW ソルバー 1 つ）。
- IP あたり 1 分 30 回の自己課制限。
- `thinking` / `search` は本文または `extra_body` で渡します（DeepThink / Web 検索）。
- `temperature` などの OpenAI パラメータは大部分が無視されます。

### curl 例

```powershell
curl.exe -s -X POST http://127.0.0.1:18081/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"Say hi"}]}'
```

### Python（OpenAI SDK）例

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

## 8. OpenCode への接続

`~/.config/opencode/opencode.json` に `deepseek-web` プロバイダが登録済みです
（設定のバックアップ：`opencode.json.bak-deepseek-web-20261225`）。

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

手順：

1. `server.py` を起動
2. OpenCode を再起動
3. モデル選択で `deepseek-web` → `deepseek-chat` / `deepseek-expert` を選ぶ

## 9. セッションの有効期限と再取得

- セッションは通常数時間有効です。
- `502` / `503` で失敗したら `capture_cdp.py` を再実行してください。
- ログイン済みの `chat.deepseek.com` タブを開いたままにすると、コピーに
  最新のログイン状態が反映されます。

## 10. トラブルシューティング

| 症状 | 原因 / 対処 |
|---|---|
| 自動化ウィンドウでキャプチャが繰り返される | 自動化が検出される。`capture_cdp.py`（通常 Chrome のコピー）を使用 |
| `PoW solver returned no answer` | チャレンジ期限切れか WASM が古い。リトライし、必要なら WASM を更新 |
| `DeepSeek API error`（401 系） | トークン期限切れ。`capture_cdp.py` を再実行 |
| `202` / `x-amzn-waf-action: challenge` | WAF Cookie 期限切れ。Chrome でチャットを再読み込みしてから再取得 |
| サーバーがすぐ終了する | バックグラウンド実行のタイムアウト。ターミナルで直接実行 |
| 応答が遅い | PoW 解決 + 直列化のため。同時リクエストを減らしてください |

## 11. セキュリティと利用規約上の注意

- **非公式プロジェクト**です。DeepSeek の利用規約（コンシューマー向け Web UI の
  自動化）と衝突する可能性があり、アカウント制限・停止のリスクがあります。
  専用アカウントの使用を推奨します。
- `session/` フォルダにはトークン・Cookie・プロファイルのコピーがあります。
  バックアップ・共有・Git コミット禁止。
- サーバーを `0.0.0.0` にバインドすると、同一ネットワークの誰でもあなたの
  アカウントでチャットできます。
- 無料ウェブチャット自体のクォータ / レート制限を超えるとアカウントが制限される
  ことがあります。過度な自動リクエストは避けてください。

## 12. ファイル構成

| ファイル | 役割 |
|---|---|
| `capture_cdp.py` | ログイン済み Chrome プロファイルのコピーと CDP によるセッション取得 |
| `auth.py` | （参考用）Playwright 自動化ログイン — キャプチャで遮断される |
| `client.py` | 純粋 HTTP クライアント（セッション / PoW / 完了 / SSE 解析） |
| `pow.py` | PoW ソルバー（公式 WASM + wasmtime） |
| `server.py` | OpenAI 互換ローカルサーバー（標準ライブラリのみ） |
| `chat_once.py` | 単発チャットのスモークテスト |
| `test_pow.py` | PoW ソルバーの検証 |
| `sha3_wasm_bg.wasm` | DeepSeek 公式 CDN の PoW モジュール（ダウンロード） |
