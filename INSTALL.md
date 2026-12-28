# Kurage Architect 導入手順書

お客様への聞き取りから、要件定義書と設計書づくりまでを進めるシステムです（1.1.0）。この文書のとおりに進めれば動きます。

---

## 0. これは何か、何が要るか

ブラウザでAIと会話しながら、要件を整理して**設計書（Word / PDF / HTML / Markdown / Mermaid構成図）**を出力します。
議事録や文字起こしを取り込んで要望の候補に分け、版ごとにお客様の確認を受けることもできます（使い方は `docs/01_使い方.md`）。
会話の内容はすべて自分のサーバーの中だけに保存され、外部のサービスには出ません。

### 動作に必要なもの

| | 内容 |
|---|---|
| OS | Linux / macOS（Windowsは WSL2 で動作します） |
| Python | 3.10 以上 |
| メモリ | 2GB以上（アプリ本体のみの場合） |
| LLM | **Ollama互換の `/api/chat` を受け付けるサーバー1台** |

**重要**: 本製品はPHPのレンタルサーバーでは動きません。Pythonが動くサーバー（VPS、社内サーバー、自分のPCなど）が必要です。
また、AIの本体（LLM）は含まれていません。別途ご用意ください。次の 1 で説明します。

---

## 1. LLMを用意する

会話と要件抽出にLLMを使います。**Ollama互換のAPIであれば、どれでも構いません。**

### 方法A: 同じマシンにOllamaを入れる（推奨・追加費用なし）

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull <お好みのモデル>
```

**モデルの選び方**: 日本語で会話し、JSONを正確に返せるものを選んでください。
12B前後の指示追従モデルで実用になります。小さすぎるモデルはJSONが壊れやすく、
要件がうまく積み上がりません。GPUがあると快適ですが、CPUでも動きます（応答は遅くなります）。

### 方法B: 社内やクラウドにある既存のLLMを使う

Ollama互換のエンドポイントがあれば、URLを指定するだけです（次の 3 で設定します）。

---

## 2. 設置する

```bash
unzip karchitect.zip
cd karchitect
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

PDF出力に使う WeasyPrint は、OSのライブラリを必要とします。

```bash
# Ubuntu / Debian
sudo apt install -y libpango-1.0-0 libpangoft2-1.0-0 libcairo2 libgdk-pixbuf-2.0-0

# macOS
brew install pango cairo gdk-pixbuf libffi
```

入らない場合でもPDF以外（Markdown / HTML / 要件JSON）は使えます。

---

## 3. 設定する

環境変数で設定します。最低限、次の2つだけ決めてください。

| 変数 | 既定値 | 説明 |
|---|---|---|
| `KARCHITECT_OLLAMA_URL` | `http://127.0.0.1:11434` | LLMのエンドポイント |
| `KARCHITECT_MODEL` | `gemma4:12b-it-qat` | 使うモデル名。ほかのモデルを使うときに指定 |

その他（必要な場合のみ）

| 変数 | 既定値 | 説明 |
|---|---|---|
| `KARCHITECT_HOST` | `127.0.0.1` | 待ち受けアドレス |
| `KARCHITECT_PORT` | `18347` | 待ち受けポート |
| `KARCHITECT_DATA_DIR` | `data` | 保存先のフォルダ（SQLite・添付した資料）。バックアップはこのフォルダごと |
| `KARCHITECT_DB` | `data/karchitect.db` | SQLiteの保存先だけを変えたいとき |
| `KARCHITECT_AI_DAILY` | `200` | 利用者1人が1日にAIへ頼める回数。`0` なら上限なし |
| `KARCHITECT_INTAKE_MAX_CHARS` | `100000` | 1回に取り込める議事録の文字数 |
| `KARCHITECT_INTAKE_CHUNK` | `2400` | 議事録をAIに読ませる1回分の文字数 |
| `KARCHITECT_LLM_TIMEOUT` | `900` | LLMの応答待ち秒数。CPU実行なら長めに |
| `KARCHITECT_NUM_PREDICT` | `4000` | 1回の生成上限トークン |
| `KARCHITECT_INTERNAL_TOKEN` | （空） | **空なら単独利用モード。** 複数人で使うときに設定 |
| `KARCHITECT_DEV_USER` | `local` | 単独利用モードでの所有者名 |
| `KARCHITECT_ADMIN_USERS` | （空） | 代理操作を許す管理者（カンマ区切り） |

---

## 4. 起動する

```bash
KARCHITECT_MODEL=<モデル名> \
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18347
```

ブラウザで `http://127.0.0.1:18347/` を開きます。
プロジェクトを作り、作りたいものを一言書けば、AIが不足を1〜3問ずつ聞いてきます。

### 常駐させる（systemd）

`systemd/karchitect.service` を雛形として同梱しています。パスとモデル名を書き換えて設置してください。

```bash
cp systemd/karchitect.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now karchitect
```

---

## 5. 使い方の流れ

1. **プロジェクトを作る** — 作りたいものを一言で書きます
2. **AIの質問に答える** — 不足している前提を1〜3問ずつ聞かれます
3. **要件が積み上がる** — 確定事項・提案・仮定・未決事項が分かれて記録されます
4. **設計書を出す** — Markdown / HTML / PDF、構成図（Mermaid）まで出力されます

段階は `discover → clarify → specify → plan → design → review → ready` の順に進みます。
チェックリストで足りない項目が見えるので、埋まったら出力してください。

---

## 5.5 参考資料（PDF・Word・Excel）を読ませる

すでにある資料をそのまま渡せます。左側の「参考資料」から追加してください。

| | |
|---|---|
| 対応形式 | PDF、Word(.docx)、Excel(.xlsx)、テキスト(.txt/.md/.csv) |
| 対応しないもの | **古い .doc / .xls**、**スキャンした画像のPDF**（文字が埋め込まれていないもの） |
| 上限 | 1ファイル10MB、1プロジェクト5件まで |
| 保存先 | `data/uploads/<プロジェクトID>/`。**外部には出ません** |

**仕組み**: 追加した時点で1回だけAIが全文を読み、要点に圧縮して保存します。
以降の会話には、その要点だけが 添えられます。全文を毎回AIへ送ると、
会話が数回で上限に達して応答が返らなくなるためです。原本はサーバーに残るので、
ファイル名をクリックすればいつでもダウンロードできます。

Excelはセル数が1万を超えると先頭だけ読みます。打ち切った場合は画面に表示されます。

---

## 6. 複数人で使う場合

既定では単独利用モード（全員が同じ `local` の所有者）です。
複数人で使うときは、**前段に認証（リバースプロキシやアプリ）を置き**、
そこからユーザー名をヘッダーで渡す構成にします。

1. `KARCHITECT_INTERNAL_TOKEN` に任意の文字列を設定
2. 前段から次のヘッダーを付けてリクエストする
   - `X-Karchitect-Token`: 上と同じ値
   - `X-Karchitect-User`: ログイン中のユーザー名
3. 管理者に代理操作させたい場合は `KARCHITECT_ADMIN_USERS` に名前を入れる

トークンを設定した状態で、正しいヘッダーが無いリクエストは401で拒否されます。
**このアプリ自体はログイン画面を持ちません。**インターネットに直接公開せず、
必ず前段で認証してください。

**お客様・確認者の画面**（`/share`）は、ログインではなく、1人ずつのリンクの鍵で開きます。社外の方に見せるときは、
`/share`・`/api/share`・`/static/share.js` だけを外に開け、残りは社内か認証の内側に置いてください。
nginx の設定の見本が `docs/03_お客様の画面を公開する.md` にあります。

---

## 6.5 AI から読む（MCP・読むだけ）

Claude Code・Claude Desktop・Codex など MCP に対応した AI から、設計の一覧・設計1件の要件（目的・範囲・機能要件・データ・決めたこと）・まだ決まっていないこと（未決事項）を読めます。打ち合わせの前に「この設計で、先に決めないと進めないことは？」と聞く、開発を始める前に機能要件と受入条件を確かめる、といった使い方です。
要件の書き換え・AI との対話・設計書の出力はできません。呼び出しは `data/mcp_log.jsonl` に残ります。

1. 合言葉を作り、環境変数に入れて起動し直す（無ければ窓口は閉じていて、`POST /mcp` は 404）

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
# systemd なら Environment=KARCHITECT_MCP_TOKEN=（作った文字列）
# 複数人モード（KARCHITECT_INTERNAL_TOKEN あり）のときは KARCHITECT_MCP_USER=（読ませる利用者名）も
```

2. AI を使う PC に `mcp/karchitect_mcp.php`（PHP 7 以上・curl）を置いて登録する

```bash
claude mcp add karchitect \
  -e KARCHITECT_URL=http://127.0.0.1:18347 \
  -e KARCHITECT_TOKEN=（作った文字列） \
  -- php /path/to/karchitect_mcp.php
```

別のマシンから使うときは、`KARCHITECT_URL` を https の URL にしてください（合言葉が平文で流れないように）。道具は `arch_projects`（設計の一覧）・`arch_project`（要件のまとめ）・`arch_questions`（未決事項）の3つです。

---

## 7. うまくいかないとき

| 症状 | 原因と対処 |
|---|---|
| 「Ollamaへの接続に失敗しました」 | `KARCHITECT_OLLAMA_URL` が違う。`curl <URL>/api/tags` で確認 |
| 応答が返らない / タイムアウト | CPU実行で遅い。`KARCHITECT_LLM_TIMEOUT` を1800などに |
| 回答が空になる | 思考型モデルで隠れトークンが上限を食っている。`KARCHITECT_NUM_PREDICT` を増やすか、別モデルに |
| 要件が積み上がらない | モデルがJSONを守れていない。より大きい指示追従モデルへ |
| PDFだけ出ない | WeasyPrint の依存ライブラリ不足。2 の OS パッケージを入れる |
| 401が返る | `KARCHITECT_INTERNAL_TOKEN` を設定したのにヘッダーが無い。6 を参照 |

動作確認は次で行えます。

```bash
.venv/bin/python -m pytest -q
# 自分のAIで、資料の中の指示に従わないかを確かめる（数分かかる）
.venv/bin/python -m tests.ai_live 1
```

1.0 から上げるときは、`data/` をコピーで残してから、ほかのファイルを置き換えて起動し直してください。表は自動で足されます。

---

## 8. カスタマイズ

AIエージェント（Claude Code、Codex など）にこの一式を渡せば、そのまま改修できます。
設計の考え方は `DESIGN.md`、AI向けの説明は `AGENTS.md` に書いてあります。

主な変更点の場所

| 変えたいもの | ファイル |
|---|---|
| AIの聞き方・性格 | `app/prompts.py` |
| 要件の項目 | `app/models.py` |
| 設計書の中身・章立て | `app/documents.py` |
| 完成判定・チェックリスト | `app/engine.py` |
| 議事録の読み取り | `app/intake.py` |
| 業務の流れ・画面の下書き | `app/drafting.py` |
| 図（SVG） | `app/figures.py` |
| Word の体裁 | `app/word.py` |
| 版・お客様の確認 | `app/review.py`、`app/studio.py`、`static/studio.js`、`static/share.js` |
| AI の窓口（MCP） | `app/main.py` の `/mcp`、`mcp/karchitect_mcp.php` |
| 画面 | `static/index.html`, `static/app.js`, `static/styles.css` |
| PDFの見た目 | `templates/design.html` |

---

## 9. ライセンス

MIT License です（`LICENSE`）。商用利用・改変・再配布・再販が自由に行えます。
同梱していない参照元OSSについては `THIRD_PARTY.md` を参照してください。
