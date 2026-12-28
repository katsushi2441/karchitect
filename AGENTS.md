# AIエージェント向けの説明（Kurage Architect）

このファイルは、Claude Code / Codex などのAIエージェントがこのコードを改修するための説明です。
`CLAUDE.md` からも同じ内容を参照します。

## これは何か

対話しながらシステム設計書を作るWebアプリ。FastAPI + SQLite + バニラJS。
利用者の発言をLLMに渡し、**要件の差分（patch）だけ**を返させて、サーバー側で統合する。

## 動かし方

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
KARCHITECT_MODEL=<モデル名> .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18347
.venv/bin/python -m pytest -q     # 改修したら必ず通す
```

## 全体の流れ

```
ブラウザ → POST /api/projects/{id}/messages
   → app/llm.py chat_turn()  … SYSTEM_PROMPT + 現在の要件JSON + 会話 を送る
   → LLMは ChatTurnDelta（差分）をJSONで返す
   → app/engine.py apply_requirements_patch() … サーバー側で統合
   → SQLiteへ保存
   → app/documents.py build_markdown() … 設計書を生成（LLMは使わない）
```

## 触るときの注意

- **完成した要件JSONをLLMに再出力させない。** 差分だけ返させてサーバーで統合する設計。
  これを崩すと、会話が長くなるほど出力上限で壊れる。
- **`app/documents.py` はテンプレート生成。** ここにLLMを入れない。
  設計書の内容が実行のたびに変わると、利用者が比較できなくなる。
- **LLMの応答は必ず失敗しうる前提で書く。** `app/llm.py` の `fallback_turn` は、
  LLMが壊れたJSONを返しても利用者の発言を失わないための経路。消さない。
- **入力の扱いは `app/input_guard.py` に集約**。分散させない。
- 認証はこのアプリの外。`KARCHITECT_INTERNAL_TOKEN` が空なら単独利用モードで
  `DEV_USER` を返す。トークンがあるときだけヘッダーを検証する。

## 1.1.0 で足したもの

- `app/intake.py` 議事録の読み取り。**元の発言が文の中に見つからない候補は捨てる**（`verify`）。人が「入れる」を押すまで要件に入れない
- `app/drafting.py` 業務の流れ・画面と帳票・処理の順番の下書き。結果は必ず `draft`
- `app/engine.py` の `keep_human_status` 「確認済み」は人だけが付ける。AI の応答の `confirmed` は採らない。**ここを通さずに AI の応答を保存しない**
- `app/documents.py` の `customer_view` お客様に出さないものを外す場所。要件の項目を足したら、お客様に出してよいかをここで決める
- `app/review.py` 版の比較と、お客様の返事の反映（AI は使わない）
- `app/studio.py` API。案件の API は必ず `project(owner, pid)` を通す。お客様の API は `member` と `seen` を通す
- 資料の文を AI に渡すときは `intake.hold` を通し、外した行を画面に出す（議事録の取り込みだけは `strip_directives`。人が1件ずつ選ぶため）
- 人が書いた・直した下書きには `source` が付く。`drafting.merge` は `source` のある項目を消さない

## よくある改修

| やりたいこと | 触る場所 |
|---|---|
| 質問の仕方・AIの口調を変える | `app/prompts.py` の `SYSTEM_PROMPT` |
| 要件の項目を増やす | `app/models.py` に追加 → `app/engine.py` の `PATCH_LIST_FIELDS` 等 → `app/documents.py` に出力を追加 |
| 設計書の章を足す | `app/documents.py` `build_markdown()` |
| 完成の判定を変える | `app/engine.py` `checklist()` `completeness()` |
| 画面 | `static/index.html` `static/app.js` `static/styles.css` |
| PDFの体裁 | `templates/design.html` |
| Word の体裁 | `app/word.py` |
| 図 | `app/figures.py` |

要件の項目を増やすときは、**models → engine → documents の3か所**を必ず揃えること。
どれか1つを忘れると、入力はできるのに設計書に出ない、という状態になる。

## ライセンス

MIT。改変・再配布・再販は自由。
