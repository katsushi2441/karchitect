# Kurage Architect

対話から、実装できる設計書へ。

Kurage Architect (`karchitect`) は、ローカルの Gemma 4 12B と相談しながら、
曖昧なアイデアを要件JSONとシステム設計書へ育てるオープンソースの設計スタジオです。
1.1.0 から、システム開発会社がお客様への聞き取りに使う機能（議事録の取り込み・業務の流れ・版・お客様の確認）を足しました。

## 主な機能

- AIがユーザーの質問へ回答しながら、不足情報を1〜3問ずつ確認
- 確定事項・提案・仮定・未決事項を分離した要件JSON
- `discover → clarify → specify → plan → design → review → ready` の仕様駆動フロー
- 機能要件、非機能要件、受入条件、データ、外部連携、リスクの継続更新
- Word、PDF、HTML、Markdown、要件JSON、Mermaid の出力。Word は会社名・ロゴ・色・改版の記録つき
- 議事録・文字起こし（貼り付け・.txt・.vtt・.srt）を、元の発言つきの候補に分ける。人が選んだものだけが要件に入る
- 業務の流れ（今と、変えたあと）・画面と帳票の一覧・処理の順番を、AI が下書きする
- 「提案」と「確認済み」を分ける。「確認済み」は人が押したときだけ付く
- 版を残し、前の版との違いを出す。社内の確認が済んだ版だけを、お客様が専用のリンクで確認する
- 利用者ごとの、AI の1日の回数の上限（`KARCHITECT_AI_DAILY`・既定200回）
- 案件ごとの消去（会話・議事録・版・添付をまとめて）
- Gemma 4 12BをOllama経由でローカル実行
- LLM障害時もユーザー回答を失わないフォールバック保存

## AI の窓口（MCP・読むだけ）

Claude などの AI から、設計の一覧・設計1件の要件（目的・範囲・機能要件・データ・決めたこと）・まだ決まっていないこと（未決事項）を読めます。
要件の書き換え・AI との対話・設計書の出力（課金対象）はしません。呼び出しは `data/mcp_log.jsonl`（PHP の入口なら `karchitect_data/mcp_log.jsonl`）に残ります。

1. Python の本体だけで使うなら、環境変数 `KARCHITECT_MCP_TOKEN`（32字以上）を入れて起動し直す（`POST /mcp`。複数人モードなら `KARCHITECT_MCP_USER` で読ませる利用者を決める）。PHP の入口を通すなら `public/karchitect_config.php` に `KARCHITECT_MCP_TOKEN` と `KARCHITECT_MCP_USER` を入れる（`?api=mcp`）。どちらも、無ければ 404（閉じている）
2. 手元の PC に `public/karchitect_mcp.php` を置き、AI に登録する

```bash
claude mcp add karchitect \
  -e KARCHITECT_URL=http://127.0.0.1:18347 \
  -e KARCHITECT_TOKEN=（サーバーに入れた合言葉） \
  -- php /path/to/karchitect_mcp.php
```

`KARCHITECT_URL` は Python の本体の URL（同じマシンなら `http://127.0.0.1:18347`）か、PHP の入口の `https://…/karchitect.php`。道具は `arch_projects`・`arch_project`・`arch_questions` の3つです。

## 説明書

- [INSTALL.md](INSTALL.md) 導入の手順
- [docs/01_使い方.md](docs/01_使い方.md) 聞き取りから、お客様の確認まで
- [docs/02_確かめたことと、確かめていないこと.md](docs/02_確かめたことと、確かめていないこと.md)
- [docs/03_お客様の画面を公開する.md](docs/03_お客様の画面を公開する.md)

## OSS統合

`vendor/`には固定コミットのGitサブモジュールとして次を配置しています。

- MetaGPT: PRD、優先順位、設計工程
- GitHub Spec Kit: 仕様化、明確化、計画、レビュー工程
- GPT Engineer: 一問ずつ確認するclarifyパターン

本体はこれらの実行時ライブラリには依存しません。ライセンスと参照元は
[THIRD_PARTY.md](THIRD_PARTY.md)を参照してください。

## 起動

```bash
git clone --recurse-submodules https://github.com/katsushi2441/karchitect.git
cd karchitect
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18347
```

ブラウザで `http://127.0.0.1:18347/` を開きます。

Ollamaには次のモデルが必要です。

```bash
ollama pull gemma4:12b-it-qat
```

Gemma 4は思考型モデルのため、Kurage ArchitectはOllama APIへ必ず
`"think": false`を指定します。

## API

| Method | Path | Description |
|---|---|---|
| GET | `/health` | API・Ollama・モデル状態 |
| GET/POST | `/api/projects` | プロジェクト一覧・作成 |
| GET | `/api/projects/{id}` | 会話・要件・設計書取得 |
| POST | `/api/projects/{id}/messages` | 設計相談 |
| PUT | `/api/projects/{id}/requirements` | 要件JSONの手動更新 |
| GET | `/api/projects/{id}/document.md` | Markdown |
| GET | `/api/projects/{id}/requirements.json` | 要件JSON |
| GET | `/api/projects/{id}/document.pdf`・`document.docx` | PDF・Word |
| GET | `/api/projects/{id}/studio` | 項目・議事録・版・リンク・記録 |
| POST | `/api/projects/{id}/intakes` | 議事録の取り込み |
| POST | `/api/projects/{id}/draft` | 業務の流れ・画面・順番の下書き |
| POST | `/api/projects/{id}/versions` | 版を作る |
| GET/POST | `/api/share…` | お客様・確認者の画面（リンクの鍵が要る） |
| GET | `/api/projects/{id}/mermaid/{diagram}` | Mermaidソース |

## 公開Web版

`https://kurage.exbridge.jp/karchitect.php` では、Kurage共通のX認証で誰でも利用できます。
PHPゲートウェイが認証済みXユーザー名と内部トークンをAPIへ渡し、プロジェクトは
ユーザー単位で分離されます。ブラウザへAPIトークンを公開しません。

公開に必要な設定は `.env.example` と
`public/karchitect_config.php.example` を参照してください。秘密値を設定後、
`scripts/deploy.sh` でPHP・UI・MermaidアセットをFTP配備します。

## データ

既定では`data/karchitect.db`へSQLite形式で保存します。会話履歴だけに依存せず、
各ターンでPydantic検証済みの完全な要件JSONを保存します。

## テスト

```bash
.venv/bin/pytest -q
```

## 導入と本

- 導入一式と導入の支援: [Kurage App Store の商品ページ](https://kappstore.exbridge.jp/app.php?id=cfb7c4a69621600f)
- このシステムを土台にした電子書籍: [『システム開発会社が始めるAIの要件聞き取りと設計書づくり』](https://www.exdirect.net/mind/system-kaihatsu-youken-kikitori-shinjigyou)

## ライセンス

MIT
