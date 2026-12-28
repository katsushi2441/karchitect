"""要件定義の仕事の画面のための API（1.1.0）。
議事録の取り込み・業務の流れなどの下書き・項目の確認・版・お客様と確認者の画面・会社の設定・案件の削除。

守っていること:
  - 案件の持ち主だけが、案件の中身と記録を読める・変えられる（持ち主でなければ 404）
  - お客様・確認者は、担当が渡した専用のリンクで、その案件の版だけを見る。鍵はハッシュだけを保存し、期限と停止がある
  - 「確認済み」は、担当・確認者・お客様の人の操作だけで付く
  - お客様には、担当の案・社内メモ・リスクの見立て・元の発言は出さない（documents.customer_view）
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import re
import secrets
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any, Callable, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field, ValidationError

from . import config, db, drafting, intake, review
from .documents import build_markdown, render_html, render_pdf
from .llm import OllamaError, json_chat
from .models import BusinessFlow, Decision, FunctionalRequirement, Integration, NonFunctionalRequirement, OpenQuestion, Requirements, ScreenItem, SequenceCase, now_iso
from .word import build_docx

logger = logging.getLogger("karchitect")
project_locks: dict[str, asyncio.Lock] = {}
TASKS: dict[str, asyncio.Task] = {}
LIMIT_MSG = "今日AIに頼める回数を使い切りました。明日またお試しください（上限は設定で変えられます）。"
BUSY_MSG = "AIが返事や下書きを作っているところです。終わってから、もう一度お試しください。"
VSTATE = {"review": "社内の確認待ち", "approved": "お客様の確認待ち", "confirmed": "お客様の確認済み", "returned": "差し戻し"}
ITEM_MODELS = {"functional_requirements": FunctionalRequirement, "non_functional_requirements": NonFunctionalRequirement, "business_flows": BusinessFlow, "screens": ScreenItem,
               "sequences": SequenceCase, "integrations": Integration, "decisions": Decision, "open_questions": OpenQuestion}
PREFIX = {"functional_requirements": "FR-", "business_flows": "BF-", "screens": "SC-", "sequences": "SQ-", "decisions": "D-", "open_questions": "Q"}
EDITABLE = {"functional_requirements": {"title", "description", "priority", "acceptance_criteria"}, "non_functional_requirements": {"category", "requirement", "target", "priority"},
            "business_flows": {"name", "kind", "steps", "problem"}, "screens": {"name", "kind", "users", "purpose", "items", "functional_ids"}, "sequences": {"name", "steps"},
            "integrations": {"name", "purpose", "protocol"}, "decisions": {"topic", "decision", "rationale"}, "open_questions": {"question", "importance", "answer"}}
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def lock_for(owner: str, pid: str) -> asyncio.Lock:
    return project_locks.setdefault(f"{owner}:{pid}", asyncio.Lock())


class IntakeIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=1_000_000)


class PickIn(BaseModel):
    accept: list[int] = Field(default_factory=list, max_length=500)
    skip: list[int] = Field(default_factory=list, max_length=500)


class ItemIn(BaseModel):
    group: Literal["functional_requirements", "non_functional_requirements", "business_flows", "screens", "sequences", "integrations", "decisions", "open_questions"]
    key: str = Field(default="", max_length=80)       # 空なら新しく足す
    action: Literal["save", "confirm", "unconfirm", "reject", "remove", "defer"] = "save"
    values: dict[str, Any] = Field(default_factory=dict)


class VersionIn(BaseModel):
    label: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=300)


class DecideIn(BaseModel):
    ok: bool
    note: str = Field(default="", max_length=500)


class MemberIn(BaseModel):
    role: Literal["customer", "reviewer"]
    name: str = Field(min_length=1, max_length=60)
    days: int = Field(default=30, ge=1, le=180)


class AnswerIn(BaseModel):
    key: str = Field(max_length=80)
    verdict: Literal["ok", "ng", "answer", "clear"]
    comment: str = Field(default="", max_length=1000)


class AnswersIn(BaseModel):
    answers: list[AnswerIn] = Field(max_length=300)
    finish: bool = False


class ProfileIn(BaseModel):
    company: str = Field(default="", max_length=80)
    person: str = Field(default="", max_length=60)
    address: str = Field(default="", max_length=160)
    contact: str = Field(default="", max_length=120)
    color: str = Field(default="#0b7285", pattern=r"^#[0-9a-fA-F]{6}$")
    note: str = Field(default="", max_length=500)
    logo: str | None = Field(default=None, max_length=900_000)      # base64。空文字で外す・None なら変えない


class DeleteIn(BaseModel):
    name: str = Field(max_length=100)


def profile_of(owner: str) -> tuple[dict, bytes | None, str]:
    r = db.one("SELECT * FROM profiles WHERE owner=?", (owner,))
    return (json.loads(r["json"]), r["logo"], r["logo_type"]) if r else ({}, None, "")


def member_by_token(token: str) -> dict | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{30,60}", token or ""):
        return None
    m = db.one("SELECT * FROM members WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    return m if m and m["active"] and m["expires_on"] >= date.today().isoformat() else None


def _version_row(pid: str, no: int) -> dict:
    v = db.one("SELECT * FROM versions WHERE project_id=? AND no=?", (pid, no))
    if not v:
        raise HTTPException(404, "その版はありません")
    return v


def _vreq(v: dict) -> Requirements:
    return Requirements.model_validate(json.loads(v["requirements_json"]))


def version_public(v: dict) -> dict:
    out = {k: v[k] for k in ("no", "label", "note", "status", "created_at", "created_by", "approved_by", "approved_at", "approve_note", "confirmed_by", "confirmed_at", "digest")}
    out["status_label"] = VSTATE[v["status"]]
    return out


def history(pid: str, upto: int | None = None) -> list[list[str]]:
    return [[f"第{v['no']}版", v["created_at"][:10], v["label"] + (f"\n{v['note']}" if v["note"] else ""), v["created_by"], (f"{v['approved_by']}\n{v['approved_at'][:10]}" if v["approved_at"] else "—"),
             (f"{v['confirmed_by']}\n{v['confirmed_at'][:10]}" if v["confirmed_at"] else "—")] for v in db.rows("SELECT * FROM versions WHERE project_id=? ORDER BY no", (pid,)) if upto is None or v["no"] <= upto]


def brand_html(owner: str) -> str:
    import html as h
    p, logo, kind = profile_of(owner)
    img = f'<img src="data:{kind};base64,{base64.b64encode(logo).decode()}" alt="" style="height:38px">' if logo else ""
    txt = " / ".join(h.escape(p[k]) for k in ("company", "person", "contact") if p.get(k))
    return f'<div class="brandline">{img}<span>{txt}</span></div>' if img or txt else ""


def make_file(owner: str, pid: str, req: Requirements, kind: str, audience: str, heading: str, state: str, upto: int | None = None) -> Response:
    """設計書を HTML・PDF・Word・Markdown にする。audience が customer のときは、社内の情報を外す。"""
    md = build_markdown(req, audience, heading); name = req.project_name or "名称未定"; base = f"{name}-{heading}"
    shown = review.customer_view(req) if audience == "customer" else req
    if kind == "html":
        return HTMLResponse(render_html(md, name, shown, brand_html(owner)), headers=NO_STORE)
    if kind == "md":
        return Response(md, media_type="text/markdown; charset=utf-8", headers={**NO_STORE, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(base + '.md')}"})
    if kind == "pdf":
        out = config.DATA_DIR / "exports" / f"{pid}-{uuid.uuid4().hex[:8]}.pdf"
        try:
            render_pdf(md, name, out, shown, brand_html(owner)); body = out.read_bytes()
        finally:
            out.unlink(missing_ok=True)
        return Response(body, media_type="application/pdf", headers={**NO_STORE, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(base + '.pdf')}"})
    p, logo, _ = profile_of(owner)
    return Response(build_docx(md, shown, p, logo, history(pid, upto), heading, state), media_type=DOCX_MIME, headers={**NO_STORE, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(base + '.docx')}"})


async def _read_intake(iid: str, model: str) -> None:
    """背景で、残りのかたまりを順に読む。1つ失敗したら止めて、続きから再開できるようにする。"""
    try:
        row = db.one("SELECT * FROM intakes WHERE id=?", (iid,))
        if not row:
            return
        chunks = intake.split_text(row["source_text"], config.INTAKE_CHUNK)
        for i in range(row["done"], len(chunks)):
            raw = await json_chat(model, intake.SYSTEM, intake.build_user(chunks[i]), intake.IntakeOut.model_json_schema())
            good, dropped = intake.verify(raw, chunks[i])
            if not db.one("SELECT 1 AS x FROM intakes WHERE id=?", (iid,)):
                return      # 途中で消された
            seen = {(x["kind"], intake._norm(x["quote"])) for x in db.rows("SELECT kind, quote FROM intake_items WHERE intake_id=?", (iid,))}
            for x in good:
                k = (x.kind, intake._norm(x.quote))
                if k not in seen:
                    seen.add(k); db.run("INSERT INTO intake_items (intake_id, kind, title, detail, speaker, quote) VALUES (?,?,?,?,?,?)", (iid, x.kind, x.title, x.detail, x.speaker, x.quote))
            db.run("UPDATE intakes SET done=?, dropped=dropped+?, status=? WHERE id=?", (i + 1, dropped, "done" if i + 1 == len(chunks) else "reading", iid))
    except Exception as exc:
        logger.warning("intake failed: %s %s", iid, type(exc).__name__)
        db.run("UPDATE intakes SET status='stopped', error=? WHERE id=?", (str(exc)[:200] if isinstance(exc, OllamaError) else "読み取りが途中で止まりました。", iid))
    finally:
        TASKS.pop(iid, None)


def _start(iid: str, model: str) -> None:
    TASKS[iid] = asyncio.create_task(_read_intake(iid, model))


def intake_public(r: dict) -> dict:
    status = "stopped" if r["status"] == "reading" and r["id"] not in TASKS else r["status"]      # サーバーが再起動したとき
    c = {x["state"]: x["n"] for x in db.rows("SELECT state, COUNT(*) AS n FROM intake_items WHERE intake_id=? GROUP BY state", (r["id"],))}
    return {**{k: r[k] for k in ("id", "title", "total", "done", "dropped", "flagged", "error", "created_at")}, "status": status, "chars": len(r["source_text"]), "pending": c.get("pending", 0), "accepted": c.get("accepted", 0), "skipped": c.get("skipped", 0)}


def _find(items: list, group: str, key: str) -> int:
    for i, x in enumerate(items):
        if review.item_key(group, x) == key:
            return i
    raise HTTPException(404, "その項目はありません。画面を開き直してください。")


def edit_item(req: Requirements, p: ItemIn) -> Requirements:
    r = req.model_copy(deep=True); items = list(getattr(r, p.group)); cls = ITEM_MODELS[p.group]; base = "proposed" if p.group == "decisions" else "draft"
    if p.group == "open_questions" and p.action in {"confirm", "unconfirm", "reject"} or p.group == "decisions" and p.action == "reject" or p.action == "defer" and p.group != "open_questions":
        raise HTTPException(400, "この項目では使えない操作です。")
    if p.action == "save":
        bad = set(p.values) - EDITABLE[p.group]
        if bad:
            raise HTTPException(400, "変えられない項目が含まれています。")
        i = _find(items, p.group, p.key) if p.key else -1; cur = items[i].model_dump() if p.key else ({"id": intake.next_id(PREFIX[p.group], items)} if p.group in PREFIX else {})
        try:
            x = cls.model_validate({**cur, **p.values})
        except ValidationError as exc:
            raise HTTPException(400, "入力を確かめてください（" + "、".join(str(e["loc"][-1]) for e in exc.errors()[:3]) + "）。") from exc
        if any(len(str(v)) > 8000 for v in p.values.values()) or not review.GROUPS[p.group][3](x).strip():
            raise HTTPException(400, "名前が空か、長すぎます。")
        if p.group == "open_questions":
            if "answer" in p.values:
                x.status, x.answered_by = ("answered", "staff") if x.answer.strip() else ("open", "")
        else:
            x.status = base      # 中身を変えたら、もう一度確かめる
            if hasattr(x, "source") and not x.source:
                x.source = "担当が直した" if p.key else "担当が書いた"      # 次の下書きで消さない（drafting.merge）
        if p.key:
            items[i] = x
        else:
            items.append(x)
        if len({review.item_key(p.group, y) for y in items}) != len(items):
            raise HTTPException(400, "同じ名前の項目が、もうあります。")
    else:
        i = _find(items, p.group, p.key)
        if p.action == "remove":
            items.pop(i)
        else:
            items[i].status = {"confirm": "confirmed", "unconfirm": base, "reject": "rejected", "defer": "deferred"}[p.action]
    setattr(r, p.group, items); r.revision += 1
    return r


def build_router(owner_dep: Callable, attachments_context: Callable[[str], str]) -> APIRouter:
    R = APIRouter()

    def project(owner: str, pid: str) -> dict:
        row = db.get_project(owner, pid)
        if not row:
            raise HTTPException(404, "Project not found")
        return row

    def me(owner: str) -> str:
        return profile_of(owner)[0].get("person", "").strip() or ("担当" if owner == config.DEV_USER else owner)

    @asynccontextmanager
    async def editing(owner: str, pid: str):
        project(owner, pid); lock = lock_for(owner, pid)
        if lock.locked():
            raise HTTPException(409, BUSY_MSG)
        async with lock:
            yield

    def save(owner: str, pid: str, req: Requirements) -> None:
        db.save_project(owner, pid, req, build_markdown(req))

    def state(owner: str, pid: str) -> dict:
        row = project(owner, pid); req = db.parse_requirements(row)
        items = {g: [{"key": review.item_key(g, x), **x.model_dump(mode="json")} for x in getattr(req, g)] for g in ITEM_MODELS}
        vs = db.rows("SELECT * FROM versions WHERE project_id=? ORDER BY no DESC", (pid,)); today = date.today().isoformat(); versions = []
        for v in vs:
            rs = db.rows("SELECT * FROM responses WHERE version_id=? ORDER BY id", (v["id"],))
            versions.append({**version_public(v), "responses": [{k: a[k] for k in ("who", "item_title", "verdict", "comment", "at", "applied_at")} for a in rs], "unapplied": sum(1 for a in rs if not a["applied_at"])})
        used = db.one("SELECT n FROM ai_use WHERE day=? AND owner=?", (now_iso()[:10], owner))
        return {"id": pid, "name": row["name"], "revision": req.revision, "items": items, "flow_notes": req.flow_notes, "versions": versions, "kinds": intake.KINDS,
                "changed_since": bool(vs) and review.digest(row["requirements_json"]) != vs[0]["digest"],
                "intakes": [intake_public(x) for x in db.rows("SELECT * FROM intakes WHERE project_id=? ORDER BY created_at DESC", (pid,))],
                "members": [{**{k: m[k] for k in ("id", "role", "name", "expires_on", "created_at", "last_at")}, "active": bool(m["active"]) and m["expires_on"] >= today} for m in db.rows("SELECT * FROM members WHERE project_id=? ORDER BY id DESC", (pid,))],
                "events": [{k: e[k] for k in ("at", "who", "action", "detail")} for e in db.rows("SELECT * FROM events WHERE project_id=? ORDER BY id DESC LIMIT 200", (pid,))],
                "ai": {"used": used["n"] if used else 0, "limit": config.AI_DAILY}, "busy": lock_for(owner, pid).locked()}

    @R.get("/api/projects/{pid}/studio")
    async def studio(pid: str, owner: str = Depends(owner_dep)):
        return state(owner, pid)

    # ---- 議事録の取り込み ----
    @R.post("/api/projects/{pid}/intakes")
    async def add_intake(pid: str, p: IntakeIn, owner: str = Depends(owner_dep)):
        row = project(owner, pid); text = intake.clean_transcript(p.text)
        if len(text) > config.INTAKE_MAX_CHARS:
            raise HTTPException(400, f"1回に取り込めるのは {config.INTAKE_MAX_CHARS:,} 文字までです（{len(text):,} 文字あります）。分けて取り込んでください。")
        if db.one("SELECT 1 AS x FROM intakes WHERE project_id=? AND source_text=?", (pid, intake.strip_directives(text)[0])):
            raise HTTPException(400, "同じ中身の記録を、もう取り込んでいます。")
        text, flagged = intake.strip_directives(text); chunks = intake.split_text(text, config.INTAKE_CHUNK)
        if not chunks:
            raise HTTPException(400, "読み取れる文がありません。")
        if not db.take_ai(owner, config.AI_DAILY, len(chunks)):
            raise HTTPException(429, f"この記録を読むには、AI を {len(chunks)} 回使います。" + LIMIT_MSG)
        iid = uuid.uuid4().hex[:12]
        db.run("INSERT INTO intakes (id, project_id, title, source_text, status, total, flagged, created_at) VALUES (?,?,?,?,?,?,?,?)", (iid, pid, p.title.strip(), text, "reading", len(chunks), flagged, now_iso()))
        db.log_event(pid, me(owner), "記録を取り込んだ", f"{p.title}（{len(text):,}文字）"); _start(iid, row["model"])
        return intake_public(db.one("SELECT * FROM intakes WHERE id=?", (iid,)))

    def intake_row(owner: str, pid: str, iid: str) -> dict:
        project(owner, pid); r = db.one("SELECT * FROM intakes WHERE id=? AND project_id=?", (iid, pid))
        if not r:
            raise HTTPException(404, "その記録はありません")
        return r

    @R.get("/api/projects/{pid}/intakes/{iid}")
    async def get_intake(pid: str, iid: str, owner: str = Depends(owner_dep)):
        r = intake_row(owner, pid, iid); req = db.parse_requirements(project(owner, pid))
        return {**intake_public(r), "source_text": r["source_text"], "kinds": intake.KINDS,
                "items": [{**{k: x[k] for k in ("id", "kind", "title", "detail", "speaker", "quote", "state")}, "known": x["state"] == "pending" and intake.is_known(x["kind"], x["title"], req)} for x in db.rows("SELECT * FROM intake_items WHERE intake_id=? ORDER BY id", (iid,))]}

    @R.post("/api/projects/{pid}/intakes/{iid}/resume")
    async def resume(pid: str, iid: str, owner: str = Depends(owner_dep)):
        r = intake_row(owner, pid, iid)
        if iid in TASKS or r["done"] >= r["total"]:
            raise HTTPException(400, "読み取りは、進んでいるか、終わっています。")
        db.run("UPDATE intakes SET status='reading', error='' WHERE id=?", (iid,)); _start(iid, project(owner, pid)["model"])      # 回数は取り込みのときに数えてある
        return intake_public(intake_row(owner, pid, iid))

    @R.post("/api/projects/{pid}/intakes/{iid}/pick")
    async def pick(pid: str, iid: str, p: PickIn, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            r = intake_row(owner, pid, iid); req = db.parse_requirements(project(owner, pid)); n = 0
            for i in p.accept:
                x = db.one("SELECT * FROM intake_items WHERE id=? AND intake_id=? AND state='pending'", (i, iid))
                if x:
                    req = intake.accept(req, x, r["title"]); db.run("UPDATE intake_items SET state='accepted' WHERE id=?", (i,)); n += 1
            for i in p.skip:
                db.run("UPDATE intake_items SET state='skipped' WHERE id=? AND intake_id=? AND state='pending'", (i, iid))
            if n:
                save(owner, pid, req); db.log_event(pid, me(owner), "候補を要件に入れた", f"{r['title']}から{n}件")
        return state(owner, pid)

    @R.delete("/api/projects/{pid}/intakes/{iid}")
    async def drop_intake(pid: str, iid: str, owner: str = Depends(owner_dep)):
        r = intake_row(owner, pid, iid)
        if t := TASKS.pop(iid, None):
            t.cancel()
        db.run("DELETE FROM intakes WHERE id=?", (iid,)); db.log_event(pid, me(owner), "取り込んだ記録を消した", r["title"])
        return state(owner, pid)

    # ---- 下書き・項目 ----
    @R.post("/api/projects/{pid}/draft")
    async def draft(pid: str, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            row = project(owner, pid); req = db.parse_requirements(row)
            if not [x for x in req.functional_requirements if x.status != "rejected"]:
                raise HTTPException(400, "機能要件がまだありません。会話か、議事録の取り込みで、先に機能を入れてください。")
            if not db.take_ai(owner, config.AI_DAILY):
                raise HTTPException(429, LIMIT_MSG)
            text, held = drafting.material(req, attachments_context(pid))
            try:
                raw = await json_chat(row["model"], drafting.SYSTEM, text, drafting.DraftOut.model_json_schema(), 6000)
            except OllamaError as exc:
                raise HTTPException(502, str(exc)) from exc
            req, n = drafting.merge(req, raw)
            if not sum(n.values()):
                raise HTTPException(502, "下書きを作れませんでした。もう一度お試しください。")
            save(owner, pid, req); db.log_event(pid, "AI", "下書きを作った", f"業務の流れ{n['business_flows']}・画面と帳票{n['screens']}・処理の順番{n['sequences']}")
        return {**state(owner, pid), "made": n, "held": held}

    @R.post("/api/projects/{pid}/item")
    async def item(pid: str, p: ItemIn, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            req = db.parse_requirements(project(owner, pid)); new = edit_item(req, p); save(owner, pid, new)
            label = review.GROUPS[p.group][0]; items = getattr(new if p.action != "remove" else req, p.group); hit = [x for x in items if review.item_key(p.group, x) == p.key] or items[-1:]
            db.log_event(pid, me(owner), {"save": "直した" if p.key else "足した", "confirm": "確認済みにした", "unconfirm": "確認を外した", "reject": "採用しないにした", "remove": "消した", "defer": "あとで決めるにした"}[p.action], f"{label}：{review.GROUPS[p.group][3](hit[0]) if hit else ''}")
        return state(owner, pid)

    @R.post("/api/projects/{pid}/flow-notes/clear")
    async def clear_notes(pid: str, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            req = db.parse_requirements(project(owner, pid)); req.flow_notes = []; req.revision += 1; save(owner, pid, req); db.log_event(pid, me(owner), "業務の話のメモを空にした")
        return state(owner, pid)

    # ---- 版 ----
    @R.post("/api/projects/{pid}/versions")
    async def add_version(pid: str, p: VersionIn, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            row = project(owner, pid); dg = review.digest(row["requirements_json"]); last = db.one("SELECT * FROM versions WHERE project_id=? ORDER BY no DESC LIMIT 1", (pid,))
            if last and last["digest"] == dg:
                raise HTTPException(400, f"第{last['no']}版から、何も変わっていません。")
            no = (last["no"] if last else 0) + 1
            db.run("INSERT INTO versions (project_id, no, label, note, requirements_json, digest, status, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?)", (pid, no, p.label.strip() or f"第{no}版", p.note.strip(), row["requirements_json"], dg, "review", now_iso(), me(owner)))
            db.log_event(pid, me(owner), "版を作った", f"第{no}版 {p.label}")
        return state(owner, pid)

    def decide(pid: str, no: int, who: str, p: DecideIn, own: bool) -> None:
        v = _version_row(pid, no)
        if v["status"] != "review":
            raise HTTPException(400, "この版は、もう社内の確認が済んでいます。")
        if not p.ok and not p.note.strip():
            raise HTTPException(400, "差し戻すときは、直してほしいところを書いてください。")
        note = (("（担当が自分で確認）" if own else "") + p.note.strip()).strip()
        db.run("UPDATE versions SET status=?, approved_by=?, approved_at=?, approve_note=? WHERE id=? AND status='review'", ("approved" if p.ok else "returned", who, now_iso() if p.ok else "", note, v["id"]))
        db.log_event(pid, who, "社内で確認した" if p.ok else "差し戻した", f"第{no}版 {note}")

    @R.post("/api/projects/{pid}/versions/{no}/decide")
    async def decide_own(pid: str, no: int, p: DecideIn, owner: str = Depends(owner_dep)):
        project(owner, pid)
        if db.one("SELECT 1 AS x FROM members WHERE project_id=? AND role='reviewer' AND active=1 AND expires_on>=?", (pid, date.today().isoformat())):
            raise HTTPException(400, "確認者を決めてあるので、確認者の画面で確認してもらってください。")
        decide(pid, no, me(owner), p, True)
        return state(owner, pid)

    @R.get("/api/projects/{pid}/versions/{no}/diff")
    async def version_diff(pid: str, no: int, base: int = Query(0, ge=0), owner: str = Depends(owner_dep)):
        """base 版（0 なら1つ前）と、no 版（no が 0 なら、いまの内容）の違い。"""
        row = project(owner, pid); last = db.one("SELECT MAX(no) AS n FROM versions WHERE project_id=?", (pid,))["n"] or 0
        new = db.parse_requirements(row) if no == 0 else _vreq(_version_row(pid, no)); b = base or (last if no == 0 else no - 1)
        return {"base": b, "no": no, "changes": review.diff(_vreq(_version_row(pid, b)) if b else Requirements(project_name=new.project_name), new)}

    @R.post("/api/projects/{pid}/versions/{no}/apply")
    async def apply(pid: str, no: int, owner: str = Depends(owner_dep)):
        async with editing(owner, pid):
            row = project(owner, pid); v = _version_row(pid, no); rs = db.rows("SELECT * FROM responses WHERE version_id=? AND applied_at=''", (v["id"],))
            if not rs:
                raise HTTPException(400, "まだ反映していない返事はありません。")
            req, n = review.apply_responses(db.parse_requirements(row), _vreq(v), [{**a, "no": no} for a in rs]); save(owner, pid, req)
            db.run("UPDATE responses SET applied_at=? WHERE version_id=? AND applied_at=''", (now_iso(), v["id"]))
            db.log_event(pid, me(owner), "お客様の返事を反映した", f"第{no}版 確認済み{n['confirmed']}・回答{n['answered']}・指摘{n['questions']}・版のあとで変わっていたもの{n['changed']}")
        return {**state(owner, pid), "applied": n}

    @R.get("/api/projects/{pid}/versions/{no}/{audience}.{kind}")
    def version_file(pid: str, no: int, audience: Literal["staff", "customer"], kind: Literal["html", "pdf", "docx", "md"], owner: str = Depends(owner_dep)):
        project(owner, pid); v = _version_row(pid, no)
        return make_file(owner, pid, _vreq(v), kind, audience, f"要件定義書 第{no}版", VSTATE[v["status"]], no)

    @R.get("/api/projects/{pid}/document.docx")
    def document_docx(pid: str, owner: str = Depends(owner_dep)):
        return make_file(owner, pid, db.parse_requirements(project(owner, pid)), "docx", "staff", "システム設計書", "作成中")

    # ---- お客様・確認者 ----
    @R.post("/api/projects/{pid}/members")
    async def add_member(pid: str, p: MemberIn, owner: str = Depends(owner_dep)):
        project(owner, pid)
        if db.one("SELECT COUNT(*) AS n FROM members WHERE project_id=? AND active=1", (pid,))["n"] >= 30:
            raise HTTPException(400, "リンクは30人までです。使わないものを止めてください。")
        token = secrets.token_urlsafe(24); until = (date.today() + timedelta(days=p.days)).isoformat()
        db.run("INSERT INTO members (project_id, role, name, token_hash, expires_on, created_at) VALUES (?,?,?,?,?,?)", (pid, p.role, p.name.strip(), hashlib.sha256(token.encode()).hexdigest(), until, now_iso()))
        db.log_event(pid, me(owner), "リンクを出した", f"{'お客様' if p.role == 'customer' else '確認者'}：{p.name}（{until}まで）")
        return {**state(owner, pid), "token": token}      # 鍵が見えるのはこの1回だけ

    @R.post("/api/projects/{pid}/members/{mid}/stop")
    async def stop_member(pid: str, mid: int, owner: str = Depends(owner_dep)):
        project(owner, pid); m = db.one("SELECT * FROM members WHERE id=? AND project_id=?", (mid, pid))
        if not m:
            raise HTTPException(404, "そのリンクはありません")
        db.run("UPDATE members SET active=0 WHERE id=?", (mid,)); db.log_event(pid, me(owner), "リンクを止めた", m["name"])
        return state(owner, pid)

    # ---- 会社の設定・案件の削除 ----
    @R.get("/api/profile")
    async def get_profile(owner: str = Depends(owner_dep)):
        p, logo, kind = profile_of(owner)
        return {**ProfileIn().model_dump(exclude={"logo"}), **p, "logo": f"data:{kind};base64,{base64.b64encode(logo).decode()}" if logo else ""}

    @R.put("/api/profile")
    async def put_profile(p: ProfileIn, owner: str = Depends(owner_dep)):
        _, logo, kind = profile_of(owner)
        if p.logo is not None:
            logo, kind = None, ""
            if p.logo:
                try:
                    logo = base64.b64decode(p.logo.split(",", 1)[-1], validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise HTTPException(400, "ロゴの画像を読めません。") from exc
                kind = "image/png" if logo.startswith(b"\x89PNG\r\n\x1a\n") else ("image/jpeg" if logo.startswith(b"\xff\xd8\xff") else "")
                if not kind or len(logo) > 400_000:
                    raise HTTPException(400, "ロゴは、400KB までの PNG か JPEG にしてください。")
        db.run("INSERT INTO profiles (owner, json, logo, logo_type) VALUES (?,?,?,?) ON CONFLICT(owner) DO UPDATE SET json=excluded.json, logo=excluded.logo, logo_type=excluded.logo_type",
               (owner, json.dumps(p.model_dump(exclude={"logo"}), ensure_ascii=False), logo, kind))
        return await get_profile(owner)

    @R.post("/api/projects/{pid}/delete")
    async def delete_project(pid: str, p: DeleteIn, owner: str = Depends(owner_dep)):
        """案件を、議事録・版・返事・添付ファイルごと消す。元に戻せない。"""
        async with editing(owner, pid):
            row = project(owner, pid)
            if p.name.strip() != row["name"].strip():
                raise HTTPException(400, "プロジェクト名が違います。消すときは、同じ名前を入れてください。")
            for x in db.rows("SELECT id FROM intakes WHERE project_id=?", (pid,)):
                if t := TASKS.pop(x["id"], None):
                    t.cancel()
            db.run("DELETE FROM projects WHERE id=? AND owner=?", (pid, owner))
            if re.fullmatch(r"[a-f0-9]{12}", pid):
                shutil.rmtree(config.DATA_DIR / "uploads" / pid, ignore_errors=True)
                for f in (config.DATA_DIR / "exports").glob(f"{pid}-*"):
                    f.unlink(missing_ok=True)
        return {"deleted": pid}

    # ---- お客様・確認者の画面（専用のリンクの鍵だけで開く） ----
    async def member(x_karchitect_share: str = Header(default="")) -> dict:
        m = member_by_token(x_karchitect_share.strip())
        if not m:
            await asyncio.sleep(0.3)
            raise HTTPException(401, "このリンクは使えません。期限が切れたか、止められています。担当の方にお知らせください。")
        return m

    def visible(m: dict) -> list[dict]:
        ok = ("approved", "confirmed") if m["role"] == "customer" else ("review", "approved", "confirmed", "returned")
        return [v for v in db.rows("SELECT * FROM versions WHERE project_id=? ORDER BY no DESC", (m["project_id"],)) if v["status"] in ok]

    def seen(m: dict, no: int) -> dict:
        v = next((x for x in visible(m) if x["no"] == no), None)
        if not v:
            raise HTTPException(404, "その版はありません")
        return v

    @R.get("/share", response_class=FileResponse)
    def share_page():
        return FileResponse(config.STATIC_DIR / "share.html", headers=NO_STORE)

    @R.get("/api/share")
    async def share(no: int = Query(0, ge=0), m: dict = Depends(member)):
        db.run("UPDATE members SET last_at=? WHERE id=?", (now_iso(), m["id"])); vs = visible(m)
        prj = db.one("SELECT owner, name FROM projects WHERE id=?", (m["project_id"],)); p, logo, kind = profile_of(prj["owner"])
        out = {"role": m["role"], "name": m["name"], "project": prj["name"], "expires_on": m["expires_on"], "company": {k: p.get(k, "") for k in ("company", "person", "contact", "color")},
               "logo": f"data:{kind};base64,{base64.b64encode(logo).decode()}" if logo else "", "versions": [{"no": v["no"], "label": v["label"], "status": v["status"], "status_label": VSTATE[v["status"]], "created_at": v["created_at"]} for v in vs]}
        if not vs:
            return {**out, "version": None}
        v = seen(m, no) if no else vs[0]; req = _vreq(v); mine = db.rows("SELECT item_key, verdict, comment, who, at FROM responses WHERE version_id=?", (v["id"],))
        prev = next((x for x in vs if x["no"] < v["no"]), None); a, b = (_vreq(prev) if prev else None), req
        if m["role"] == "customer":
            a, b = review.customer_view(a) if a else None, review.customer_view(b)
        return {**out, "version": {k: v[k] for k in ("no", "label", "note", "status", "confirmed_by", "confirmed_at", "approved_by", "approved_at")} | {"status_label": VSTATE[v["status"]], "latest": v["no"] == vs[0]["no"], "approve_note": v["approve_note"] if m["role"] == "reviewer" else ""},
                "items": review.review_items(req, m["role"]), "answers": {r["item_key"]: {k: r[k] for k in ("verdict", "comment", "who", "at")} for r in mine}, "previous": prev["no"] if prev else 0, "changes": review.diff(a, b) if a else []}

    @R.get("/api/share/document/{no}.{kind}")
    def share_file(no: int, kind: Literal["html", "pdf", "docx"], m: dict = Depends(member)):
        v = seen(m, no); owner = db.one("SELECT owner FROM projects WHERE id=?", (m["project_id"],))["owner"]
        return make_file(owner, m["project_id"], _vreq(v), kind, "customer" if m["role"] == "customer" else "staff", f"要件定義書 第{no}版", VSTATE[v["status"]], no)

    @R.post("/api/share/answers/{no}")
    async def share_answers(no: int, p: AnswersIn, m: dict = Depends(member)):
        if m["role"] != "customer":
            raise HTTPException(403, "この操作は、お客様の画面だけで使えます。")
        v = seen(m, no)
        if v["status"] != "approved" or v["no"] != visible(m)[0]["no"]:
            raise HTTPException(400, "この版の確認は終わっているか、新しい版が出ています。画面を開き直してください。")
        items = {x["key"]: x for x in review.review_items(_vreq(v))}
        for a in p.answers:
            it = items.get(a.key)
            if not it or (it["ask"] == "answer") != (a.verdict == "answer") and a.verdict != "clear":
                raise HTTPException(400, "確かめる項目が違います。画面を開き直してください。")
            if a.verdict in {"ng", "answer"} and not a.comment.strip():
                raise HTTPException(400, f"「{it['title'][:40]}」に、内容を書いてください。")
        for a in p.answers:
            if a.verdict == "clear":
                db.run("DELETE FROM responses WHERE version_id=? AND item_key=? AND applied_at=''", (v["id"], a.key)); continue
            db.run("INSERT INTO responses (version_id, member_id, who, item_key, item_title, verdict, comment, at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(version_id, item_key) DO UPDATE SET member_id=excluded.member_id, who=excluded.who, verdict=excluded.verdict, comment=excluded.comment, at=excluded.at, applied_at=''",
                   (v["id"], m["id"], m["name"], a.key, items[a.key]["title"][:200], a.verdict, a.comment.strip(), now_iso()))
        if p.answers:
            db.log_event(m["project_id"], m["name"], "お客様が返事をした", f"第{no}版 {len(p.answers)}件")
        if p.finish:
            rs = {r["item_key"]: r["verdict"] for r in db.rows("SELECT item_key, verdict FROM responses WHERE version_id=?", (v["id"],))}
            left = [x for k, x in items.items() if x["ask"] == "ok" and rs.get(k) != "ok"] + [x for k, x in items.items() if x["ask"] == "answer" and x["blocking"] and k not in rs]
            if left:
                raise HTTPException(400, f"まだ「これでよい」になっていない項目か、先に決める質問が {len(left)} 件あります（{left[0]['title'][:30]} など）。")
            db.run("UPDATE versions SET status='confirmed', confirmed_by=?, confirmed_at=? WHERE id=? AND status='approved'", (m["name"], now_iso(), v["id"]))
            db.log_event(m["project_id"], m["name"], "お客様がこの版を確認した", f"第{no}版 内容の印 {v['digest'][:16]}")
        return await share(no, m)

    @R.post("/api/share/decide/{no}")
    async def share_decide(no: int, p: DecideIn, m: dict = Depends(member)):
        if m["role"] != "reviewer":
            raise HTTPException(403, "この操作は、確認者の画面だけで使えます。")
        seen(m, no); decide(m["project_id"], no, m["name"], p, False)
        return await share(no, m)

    return R
