from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, attachments, studio
from .config import ADMIN_USERS, AI_DAILY, DATA_DIR, DEFAULT_MODEL, DEV_USER, INTERNAL_TOKEN, MCP_TOKEN, MCP_USER, STATIC_DIR
from .db import (
    add_attachment,
    add_message,
    create_project,
    delete_attachment,
    get_attachment,
    get_messages,
    get_project,
    init_db,
    list_attachments,
    list_owners,
    list_projects,
    parse_requirements,
    save_project,
    take_ai,
)
from .documents import build_markdown, render_html, render_pdf, requirements_json

# 参考資料の保存先。data/uploads/<プロジェクトID>/ に置き、外部へは出さない。
UPLOAD_DIR = DATA_DIR / "uploads"
MAX_FILES_PER_PROJECT = attachments.MAX_FILES_PER_PROJECT
from .engine import (
    PRESERVED_LIST_FIELDS,
    bootstrap_message,
    completeness,
    fallback_turn,
    next_action,
    preserve_existing_content,
    should_autocomplete,
    missing_items,
    user_is_done,
)
from .intake import hold
from .input_guard import append_raw_note, classify_user_input, completion_body
from .llm import OllamaError, chat_turn, health as ollama_health, summarize_attachment, finalize_design
from .models import (
    MessageCreate,
    ProjectCreate,
    ProjectDetail,
    ProjectSummary,
    Requirements,
    now_iso,
)
from .policies import (
    apply_policy_choice,
    design_policy_warnings,
    enforce_design_policies,
    next_policy_question,
    parse_policy_answer,
)

logger = logging.getLogger("karchitect")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Kurage Architect API",
    description="Conversational system design studio powered by local Gemma",
    version=__version__,
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/images", StaticFiles(directory=STATIC_DIR / "images"), name="images")
project_locks = studio.project_locks


def _valid_username(value: str) -> bool:
    return bool(value) and len(value) <= 200 and not any(ord(char) < 32 for char in value)


def is_admin(username: str) -> bool:
    return username in ADMIN_USERS


def authenticated_owner(
    x_karchitect_token: str = Header(default=""),
    x_karchitect_user: str = Header(default=""),
    x_karchitect_act_as: str = Header(default=""),
) -> str:
    """操作対象のオーナー。管理者だけ X-Karchitect-Act-As で代理操作できる。

    代理操作はテスターが詰まったときに運営が直接手当てするためのもの。
    管理者以外がヘッダを付けても無視せず 403 にする（黙って自分の
    データを操作すると、代理できたと誤解したまま作業が進む）。
    """
    if not INTERNAL_TOKEN:
        return DEV_USER
    if not x_karchitect_token or not hmac.compare_digest(
        x_karchitect_token.encode("utf-8"),
        INTERNAL_TOKEN.encode("utf-8"),
    ):
        raise HTTPException(status_code=401, detail="Invalid internal token")
    owner = x_karchitect_user.strip()
    if not _valid_username(owner):
        raise HTTPException(status_code=401, detail="Authenticated user is required")
    act_as = x_karchitect_act_as.strip()
    if not act_as or act_as == owner:
        return owner
    if not is_admin(owner):
        raise HTTPException(status_code=403, detail="代理操作は管理者のみ利用できます")
    if not _valid_username(act_as):
        raise HTTPException(status_code=400, detail="代理操作の対象ユーザーが不正です")
    logger.info("admin %s acting as %s", owner, act_as)
    return act_as


def _row_summary(row: dict) -> ProjectSummary:
    req = parse_requirements(row)
    return ProjectSummary(
        id=row["id"],
        name=row["name"],
        stage=req.stage,
        completeness=completeness(req),
        model=row["model"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _detail(owner: str, project_id: str) -> ProjectDetail:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    req = parse_requirements(row)
    return ProjectDetail(
        **_row_summary(row).model_dump(),
        initial_idea=row["initial_idea"],
        requirements=req,
        messages=get_messages(owner, project_id),
        document_markdown=row["document_markdown"],
        llm_warning=row["llm_warning"],
        design_warnings=design_policy_warnings(req),
        policy_question=next_policy_question(req),
        next_action=next_action(req),
    )


@app.get("/", response_class=FileResponse)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health(owner: str = Depends(authenticated_owner)) -> dict:
    ollama = await ollama_health()
    return {
        "ok": True,
        "service": "karchitect",
        "version": __version__,
        "default_model": DEFAULT_MODEL,
        "ollama": ollama,
        "authenticated": bool(owner),
    }


@app.get("/api/admin/users")
def admin_users(
    x_karchitect_token: str = Header(default=""),
    x_karchitect_user: str = Header(default=""),
) -> dict:
    """代理操作の対象にできる利用者の一覧。管理者専用・読み取りのみ。"""
    if INTERNAL_TOKEN:
        if not x_karchitect_token or not hmac.compare_digest(
            x_karchitect_token.encode("utf-8"), INTERNAL_TOKEN.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="Invalid internal token")
        requester = x_karchitect_user.strip()
        if not is_admin(requester):
            raise HTTPException(status_code=403, detail="管理者のみ利用できます")
    return {"users": list_owners()}


@app.get("/api/projects", response_model=list[ProjectSummary])
def projects(owner: str = Depends(authenticated_owner)) -> list[ProjectSummary]:
    return [_row_summary(row) for row in list_projects(owner)]


@app.post("/api/projects", response_model=ProjectDetail)
def new_project(
    payload: ProjectCreate,
    owner: str = Depends(authenticated_owner),
) -> ProjectDetail:
    row = create_project(owner, payload)
    req = parse_requirements(row)
    document = build_markdown(req)
    save_project(owner, row["id"], req, document)
    add_message(owner, row["id"], "assistant", bootstrap_message(req))
    return _detail(owner, row["id"])


@app.get("/api/projects/{project_id}", response_model=ProjectDetail)
def project(project_id: str, owner: str = Depends(authenticated_owner)) -> ProjectDetail:
    return _detail(owner, project_id)


@app.put("/api/projects/{project_id}/requirements", response_model=ProjectDetail)
def replace_requirements(
    project_id: str,
    requirements: Requirements,
    owner: str = Depends(authenticated_owner),
) -> ProjectDetail:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    if studio.lock_for(owner, project_id).locked():
        raise HTTPException(status_code=409, detail=studio.BUSY_MSG)
    requirements.revision = max(requirements.revision, parse_requirements(row).revision + 1)
    document = build_markdown(requirements)
    save_project(owner, project_id, requirements, document)
    add_message(owner, project_id, "system", "要件JSONが手動更新されました。")
    return _detail(owner, project_id)


def _attachments_context(project_id: str) -> str:
    """添付資料の要点を、会話へ添えられる大きさにまとめる。

    ここで渡すのは要約だけ。元のファイル全文は渡さない（トークンが破綻するため）。
    """
    rows = list_attachments(project_id)
    if not rows:
        return ""
    parts = []
    for row in rows:
        summary = (row["summary"] or "").strip()
        if not summary:
            continue
        parts.append(f"### {row['filename']}\n{summary}")
    context = "\n\n".join(parts)
    # 5ファイル×要約で膨らみすぎないよう、ここでも上限を置く
    return hold(context)[0][:8000]      # 1.0 のときに保存した要約にも効くように、渡す直前に外す


# ---------------------------------------------------------------------------
# 参考資料（添付ファイル）
# アップロード時に一度だけ全文をAIへ渡して要約し、以降の会話では要約だけを使う。
# 全文を毎ターン送ると 1ターン9,000トークンの土台に数万トークンが乗って破綻する。
# ---------------------------------------------------------------------------

@app.get("/api/projects/{project_id}/attachments")
def attachments_index(project_id: str, owner: str = Depends(authenticated_owner)) -> dict:
    if not get_project(owner, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    items = [
        {
            "id": a["id"], "filename": a["filename"], "filesize": a["filesize"],
            "summary": a["summary"], "extract_note": a["extract_note"],
            "created_at": a["created_at"],
        }
        for a in list_attachments(project_id)
    ]
    return {"items": items, "max_files": MAX_FILES_PER_PROJECT}


@app.post("/api/projects/{project_id}/attachments")
async def upload_attachment(
    project_id: str,
    file: UploadFile = File(...),
    owner: str = Depends(authenticated_owner),
) -> dict:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")

    existing = list_attachments(project_id)
    if len(existing) >= MAX_FILES_PER_PROJECT:
        raise HTTPException(
            status_code=400,
            detail=f"参考資料は1つのプロジェクトにつき{MAX_FILES_PER_PROJECT}件までです。不要なものを削除してからお試しください。",
        )

    filename = (file.filename or "").strip() or "資料"
    try:
        attachments.check_filename(filename)
    except attachments.AttachmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    body = await file.read()
    if len(body) > attachments.MAX_FILE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"ファイルが大きすぎます（上限{attachments.MAX_FILE_BYTES // (1024*1024)}MB）。",
        )
    if not body:
        raise HTTPException(status_code=400, detail="ファイルが空です。")

    attachment_id = uuid.uuid4().hex[:16]
    folder = UPLOAD_DIR / project_id
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{attachment_id}{Path(filename).suffix.lower()}"
    stored.write_bytes(body)

    try:
        extracted = attachments.extract(stored, filename)
    except attachments.AttachmentError as exc:
        stored.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 資料の中の、AI に向けた指示らしい行は読ませない。資料は利用者の指示ではない。
    text, held = hold(extracted.text); flagged = len(held)
    if flagged:
        extracted.note = (extracted.note + f" AIへの指示のように読める{flagged}行は、読ませずに外しました。").strip()
    # 要約に失敗しても、今日の回数を使い切っていても、資料は残す。抽出テキストの先頭を代わりに入れておく。
    try:
        if not take_ai(owner, AI_DAILY):
            raise OllamaError("daily limit")
        summary = hold(await summarize_attachment(row["model"] or DEFAULT_MODEL, filename, text))[0]
    except Exception:
        summary = text[:1500]

    record = add_attachment(
        project_id=project_id, attachment_id=attachment_id, filename=filename,
        stored_path=str(stored), filesize=len(body), summary=summary,
        extract_note=extracted.note,
    )
    add_message(owner, project_id, "system", f"参考資料を追加しました: {filename}")
    return {
        "id": record["id"], "filename": filename, "filesize": len(body),
        "summary": summary, "extract_note": extracted.note, "created_at": record["created_at"],
    }


@app.get("/api/projects/{project_id}/attachments/{attachment_id}/original")
def attachment_original(
    project_id: str, attachment_id: str, owner: str = Depends(authenticated_owner)
) -> FileResponse:
    if not get_project(owner, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    record = get_attachment(project_id, attachment_id)
    if not record:
        raise HTTPException(status_code=404, detail="Attachment not found")
    path = Path(record["stored_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="元のファイルが見つかりません")
    return FileResponse(
        path, filename=record["filename"],
        headers={"Content-Disposition": f'attachment; filename="{record["filename"]}"'},
    )


@app.delete("/api/projects/{project_id}/attachments/{attachment_id}")
def remove_attachment(
    project_id: str, attachment_id: str, owner: str = Depends(authenticated_owner)
) -> dict:
    if not get_project(owner, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    record = get_attachment(project_id, attachment_id)
    if not record:
        raise HTTPException(status_code=404, detail="Attachment not found")
    Path(record["stored_path"]).unlink(missing_ok=True)
    delete_attachment(project_id, attachment_id)
    return {"deleted": attachment_id}


@app.post("/api/projects/{project_id}/messages", response_model=ProjectDetail)
async def send_message(
    project_id: str,
    payload: MessageCreate,
    owner: str = Depends(authenticated_owner),
) -> ProjectDetail:
    lock = project_locks.setdefault(f"{owner}:{project_id}", asyncio.Lock())
    async with lock:
        row = get_project(owner, project_id)
        if not row:
            raise HTTPException(status_code=404, detail="Project not found")
        req = parse_requirements(row)
        history_models = get_messages(owner, project_id, limit=30)
        history = [{"role": message.role, "content": message.content} for message in history_models]
        content = payload.content.strip()
        decision = classify_user_input(content, req, history_models)
        add_message(owner, project_id, "user", content)

        if decision.action == "save_only":
            updated = append_raw_note(req, content)
            save_project(owner, project_id, updated, build_markdown(updated), llm_warning="")
            add_message(owner, project_id, "assistant", decision.response)
            logger.info("LLM skipped for continuation: owner=%s project=%s", owner, project_id)
            return _detail(owner, project_id)

        if decision.action in {"reject", "duplicate"}:
            add_message(owner, project_id, "assistant", decision.response)
            logger.info(
                "LLM skipped for %s input: owner=%s project=%s",
                decision.action, owner, project_id,
            )
            return _detail(owner, project_id)

        policy_question = next_policy_question(req)
        if policy_question is not None:
            policy_choice = parse_policy_answer(content, policy_question.code)
            if policy_choice in {"prohibited", "allowed"}:
                updated = apply_policy_choice(req, policy_question.code, policy_choice)
                if policy_question.code == "RUNTIME_AI_USAGE":
                    response = (
                        "実行時にAIを使わない方針を確定しました。ローカルモデルも使わず、"
                        "固定ルール、通常処理、担当者確認だけで設計します。"
                        if policy_choice == "prohibited"
                        else "実行時AIの利用を許可する方針を確定しました。利用箇所と実行方式も設計します。"
                    )
                else:
                    response = (
                        "有料の外部APIを使わない方針を確定しました。公開データ取込または"
                        "担当者入力で設計します。"
                        if policy_choice == "prohibited"
                        else "有料外部APIの利用を許可する方針を確定しました。利用箇所と費用上限も設計します。"
                    )
                following = next_policy_question(updated)
                if following is not None:
                    response += f"\n\n続けて確認します。{following.question}"
            else:
                note = completion_body(content) or content
                updated = append_raw_note(req, note) if note != "入力完了" else req
                response = (
                    "設計を進める前に確認が必要です。\n\n"
                    + policy_question.question
                )
            save_project(owner, project_id, updated, build_markdown(updated), llm_warning="")
            add_message(owner, project_id, "assistant", response)
            logger.info("LLM skipped for paid AI policy: owner=%s project=%s", owner, project_id)
            return _detail(owner, project_id)

        body = completion_body(content)
        if body:
            req = append_raw_note(req, body)
        if not take_ai(owner, AI_DAILY):
            updated = append_raw_note(req, content) if not body else req
            save_project(owner, project_id, updated, build_markdown(updated), llm_warning="")
            add_message(owner, project_id, "assistant", "いただいた内容は要件メモに残しました。" + studio.LIMIT_MSG)
            return _detail(owner, project_id)
        warning = ""
        try:
            turn = await chat_turn(
                row["model"], req, history, content, _attachments_context(project_id)
            )
        except (OllamaError, ValueError, json.JSONDecodeError) as exc:
            warning = str(exc)
            # ログに残さないと障害に気づけない。2026-08-03にLLMタイムアウトで
            # 利用者の作業が止まったが、記録がDBのllm_warning列にしか無く、
            # サービスのログには何も出ていなかった。
            logger.warning(
                "LLM turn failed: owner=%s project=%s model=%s history=%d 文字数=%d: %s",
                owner, project_id, row["model"], len(history),
                len(content), warning,
            )
            turn = fallback_turn(req, content, warning)
        # LLMが出し忘れた項目で、確定済みの内容を消さない。
        turn.requirements = preserve_existing_content(req, turn.requirements)
        turn.requirements = enforce_design_policies(turn.requirements)
        dropped = [
            name
            for name in PRESERVED_LIST_FIELDS
            if (getattr(req, name, None) or []) and not (getattr(turn.requirements, name, None) or [])
        ]
        if dropped:  # 埋め戻し後も空なら異常。気づけるように残す
            logger.warning("requirements sections still empty after preserve: %s", dropped)
        # 機能要件が揃ったのに設計側の項目が空、という状態で止めない。
        # 利用者はシステム設計の専門家ではないので、スコープやリスクを尋ねても
        # 答えられず完成度が上がらないまま放置される(実際の案件が
        # 80%で停止した)。業務上のblockingな未決が無ければAIが埋めて仕上げる。
        # 「入力完了」が押されていたら、blockingな未決が残っていてもAIが決めて進める。
        # もう伝えることが無いと言っている相手に問い続けても前へ進まない。
        done = user_is_done(content)
        if not warning and should_autocomplete(turn.requirements, user_done=done) and take_ai(owner, AI_DAILY):
            missing = [item["label"] for item in missing_items(turn.requirements)]
            try:
                final = await finalize_design(
                    row["model"], turn.requirements, history, missing,
                    _attachments_context(project_id), user_done=done,
                )
                final.requirements = preserve_existing_content(turn.requirements, final.requirements)
                final.requirements = enforce_design_policies(final.requirements)
                turn.requirements = final.requirements
                turn.assistant_message = (
                    turn.assistant_message.rstrip()
                    + "\n\n"
                    + final.assistant_message.strip()
                )
                logger.info(
                    "autocompleted design: owner=%s project=%s 埋めた項目=%s",
                    owner, project_id, missing,
                )
            except (OllamaError, ValueError, json.JSONDecodeError) as exc:
                # 仕上げに失敗しても、直前のターンの結果は保存する。
                logger.warning(
                    "autocomplete failed: owner=%s project=%s: %s", owner, project_id, exc
                )

        document = build_markdown(turn.requirements)
        save_project(owner, project_id, turn.requirements, document, llm_warning=warning)
        add_message(owner, project_id, "assistant", turn.assistant_message)
        return _detail(owner, project_id)


@app.post("/api/projects/{project_id}/finalize", response_model=ProjectDetail)
async def finalize(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> ProjectDetail:
    """残っている設計項目をAIに埋めさせて仕上げる。

    自動仕上げが入る前に作られ、80%などで止まったままのプロジェクト用。
    利用者に設計の質問をせず、こちらで決めて埋める。
    """
    if not get_project(owner, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    lock = studio.lock_for(owner, project_id)
    if lock.locked():
        raise HTTPException(status_code=409, detail=studio.BUSY_MSG)
    async with lock:
        return await _finalize(owner, project_id)


async def _finalize(owner: str, project_id: str) -> ProjectDetail:
    row = get_project(owner, project_id)
    req = parse_requirements(row)
    missing = [item["label"] for item in missing_items(req)]
    if not missing:
        return _detail(owner, project_id)
    if not req.functional_requirements:
        raise HTTPException(
            status_code=400,
            detail="機能要件がまだありません。先に何を作るかを相談してください。",
        )
    if not take_ai(owner, AI_DAILY):
        raise HTTPException(status_code=429, detail=studio.LIMIT_MSG)
    history_models = get_messages(owner, project_id, limit=30)
    history = [{"role": m.role, "content": m.content} for m in history_models]
    try:
        final = await finalize_design(
            row["model"], req, history, missing, _attachments_context(project_id)
        )
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail=f"仕上げに失敗しました: {exc}") from exc
    updated = enforce_design_policies(preserve_existing_content(req, final.requirements))
    save_project(owner, project_id, updated, build_markdown(updated), llm_warning="")
    add_message(owner, project_id, "assistant", final.assistant_message)
    logger.info("finalized: owner=%s project=%s 埋めた項目=%s", owner, project_id, missing)
    return _detail(owner, project_id)


@app.post("/api/projects/{project_id}/regenerate", response_model=ProjectDetail)
def regenerate(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> ProjectDetail:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    if studio.lock_for(owner, project_id).locked():
        raise HTTPException(status_code=409, detail=studio.BUSY_MSG)
    req = parse_requirements(row)
    # 再生成が成功した時点で、前回のLLM警告は事実ではなくなる。引き継ぐと
    # 解消済みのエラーが画面に出続ける(2026-08-03、利用者の画面に残り続けた)。
    save_project(owner, project_id, req, build_markdown(req), llm_warning="")
    return _detail(owner, project_id)


@app.get("/api/projects/{project_id}/document.md", response_class=PlainTextResponse)
def document_markdown(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> PlainTextResponse:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return PlainTextResponse(
        row["document_markdown"],
        headers={"Content-Disposition": f'attachment; filename="{project_id}-system-design.md"'},
    )


@app.get("/api/projects/{project_id}/requirements.json")
def document_json(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> JSONResponse:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    req = parse_requirements(row)
    return JSONResponse(
        req.model_dump(mode="json"),
        headers={"Content-Disposition": f'attachment; filename="{project_id}-requirements.json"'},
    )


@app.get("/api/projects/{project_id}/document.html", response_class=HTMLResponse)
def document_html(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> HTMLResponse:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return HTMLResponse(render_html(row["document_markdown"], row["name"], parse_requirements(row), studio.brand_html(owner)))


@app.get("/api/projects/{project_id}/document.pdf", response_class=FileResponse)
def document_pdf(
    project_id: str,
    owner: str = Depends(authenticated_owner),
) -> FileResponse:
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    export = DATA_DIR / "exports" / f"{project_id}-system-design.pdf"
    render_pdf(row["document_markdown"], row["name"], export, parse_requirements(row), studio.brand_html(owner))
    return FileResponse(
        export,
        media_type="application/pdf",
        filename=f"{project_id}-system-design.pdf",
    )


@app.get("/api/projects/{project_id}/mermaid/{diagram}", response_class=PlainTextResponse)
def mermaid_source(
    project_id: str,
    diagram: str,
    owner: str = Depends(authenticated_owner),
) -> PlainTextResponse:
    if diagram not in {"architecture", "class", "sequence", "flow"}:
        raise HTTPException(status_code=404, detail="Unknown diagram")
    row = get_project(owner, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    text = row["document_markdown"]
    blocks = re_mermaid_blocks(text)
    marks = {"architecture": "%% kar:arch", "class": "%% kar:class", "sequence": "%% kar:seq:", "flow": "%% kar:flow:"}
    if "%% kar:" in text:      # 1.1.0 から。図の数が案件ごとに違うので、順番でなく印で選ぶ
        blocks = [b for b in blocks if marks[diagram] in b]
        index = 0
    else:
        index = {"architecture": 0, "class": 1, "sequence": 2, "flow": 99}[diagram]
    if len(blocks) <= index:
        raise HTTPException(status_code=404, detail="その図は、まだありません")
    return PlainTextResponse(
        blocks[index] if index or "%% kar:" not in text else "\n\n".join(blocks),
        headers={"Content-Disposition": f'attachment; filename="{project_id}-{diagram}.mmd"'},
    )


def re_mermaid_blocks(markdown_text: str) -> list[str]:
    import re

    return [block.strip() for block in re.findall(r"```mermaid\s*(.*?)```", markdown_text, re.DOTALL)]


app.include_router(studio.build_router(authenticated_owner, _attachments_context))


# ---- AI の窓口（MCP・読むだけ・2026-12-05） ----
# 手元の public/karchitect_mcp.php（stdio の MCP サーバー）から POST /mcp {cmd,args,agent}・
# ヘッダ X-KArchitect-MCP-Token で呼ぶ。PHP の入口（karchitect.php?api=mcp）と同じ形で返す。
# 要件の書き換え・AI との対話・設計書の出力はしない。呼び出しは data/mcp_log.jsonl に残す。
MCP_IMPORTANCE = {"blocking": 0, "important": 1, "optional": 2}


def _mcp_out(status: int, data) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


@app.post("/mcp")
async def mcp(payload: dict, x_karchitect_mcp_token: str = Header(default="")) -> JSONResponse:
    if len(MCP_TOKEN) < 32:
        return _mcp_out(404, {"error": "not found"})
    if not x_karchitect_mcp_token or not hmac.compare_digest(
        x_karchitect_mcp_token.encode("utf-8"), MCP_TOKEN.encode("utf-8")
    ):
        await asyncio.sleep(0.3)
        return _mcp_out(401, {"error": "トークンが違います"})
    cmd = payload.get("cmd")
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    if cmd not in ("projects", "project", "questions"):
        return _mcp_out(400, {"error": "使えるのは projects・project・questions です"})
    agent = "".join(c for c in str(payload.get("agent", ""))[:60] if ord(c) >= 32)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with (DATA_DIR / "mcp_log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": now_iso(), "agent": agent, "cmd": cmd,
                                 "project_id": str(args.get("project_id", ""))[:20]}, ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("mcp log write failed")
    owner = MCP_USER
    if cmd == "projects":
        return _mcp_out(200, [
            {"id": s.id, "name": s.name, "stage": s.stage, "completeness": s.completeness, "updated_at": s.updated_at}
            for s in (_row_summary(r) for r in list_projects(owner))
        ])
    pid = args.get("project_id")
    if not isinstance(pid, str) or not re.fullmatch(r"[a-f0-9]{12}", pid):
        return _mcp_out(400, {"error": "project_id は12桁の英数字です"})
    if not get_project(owner, pid):
        return _mcp_out(404, {"error": "その設計はありません"})
    d = _detail(owner, pid)
    req = d.requirements
    na = d.next_action.model_dump() if hasattr(d.next_action, "model_dump") else d.next_action
    if cmd == "questions":
        qs = [{"id": q.id, "question": q.question, "category": q.category, "importance": q.importance}
              for q in req.open_questions if q.status == "open"]
        qs.sort(key=lambda q: MCP_IMPORTANCE.get(q["importance"], 9))
        return _mcp_out(200, {"project": d.name, "stage": d.stage, "open_questions": qs, "next_action": na})
    return _mcp_out(200, {
        "id": d.id, "name": d.name, "stage": d.stage, "completeness": d.completeness,
        "summary": req.summary, "purpose": req.purpose, "target_users": req.target_users,
        "in_scope": req.in_scope, "out_of_scope": req.out_of_scope,
        "functional_requirements": [
            {"id": f.id, "title": f.title, "priority": f.priority, "status": f.status,
             "acceptance_criteria": f.acceptance_criteria} for f in req.functional_requirements],
        "data_entities": [{"name": e.name, "purpose": e.purpose} for e in req.data_entities],
        "decisions": [{"topic": x.topic, "decision": x.decision, "status": x.status} for x in req.decisions],
        "constraints": req.constraints,
        "open_questions_count": sum(1 for q in req.open_questions if q.status == "open"),
        "design_warnings": [w.model_dump() if hasattr(w, "model_dump") else w for w in d.design_warnings],
        "next_action": na, "updated_at": d.updated_at,
    })
