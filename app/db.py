from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .config import DB_PATH, DEFAULT_MODEL
from .models import Message, ProjectCreate, Requirements, now_iso


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL DEFAULT 'local',
    name TEXT NOT NULL,
    initial_idea TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    stage TEXT NOT NULL,
    requirements_json TEXT NOT NULL,
    document_markdown TEXT NOT NULL DEFAULT '',
    llm_warning TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_project ON messages(project_id, id);
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    filesize INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    extract_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attachments_project ON attachments(project_id, created_at);
-- 1.1.0: 議事録の取り込み・版・お客様と確認者の画面・記録
CREATE TABLE IF NOT EXISTS intakes (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL, source_text TEXT NOT NULL, status TEXT NOT NULL, total INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0,
    dropped INTEGER NOT NULL DEFAULT 0, flagged INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intake_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, intake_id TEXT NOT NULL REFERENCES intakes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', speaker TEXT NOT NULL DEFAULT '', quote TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    no INTEGER NOT NULL, label TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', requirements_json TEXT NOT NULL, digest TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    approved_by TEXT NOT NULL DEFAULT '', approved_at TEXT NOT NULL DEFAULT '', approve_note TEXT NOT NULL DEFAULT '',
    confirmed_by TEXT NOT NULL DEFAULT '', confirmed_at TEXT NOT NULL DEFAULT '', UNIQUE(project_id, no)
);
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    role TEXT NOT NULL, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, expires_on TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, last_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT, version_id INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE, member_id INTEGER NOT NULL,
    who TEXT NOT NULL, item_key TEXT NOT NULL, item_title TEXT NOT NULL, verdict TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT '', UNIQUE(version_id, item_key)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    at TEXT NOT NULL, who TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, id);
CREATE TABLE IF NOT EXISTS ai_use (day TEXT NOT NULL, owner TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, owner));
CREATE TABLE IF NOT EXISTS profiles (owner TEXT PRIMARY KEY, json TEXT NOT NULL, logo BLOB, logo_type TEXT NOT NULL DEFAULT '');
"""


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
        if "owner" not in columns:
            conn.execute("ALTER TABLE projects ADD COLUMN owner TEXT NOT NULL DEFAULT 'local'")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_projects_owner_updated "
            "ON projects(owner, updated_at DESC)"
        )


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def create_project(owner: str, payload: ProjectCreate) -> dict:
    project_id = uuid.uuid4().hex[:12]
    created = now_iso()
    requirements = Requirements(
        project_name=payload.name,
        summary=payload.initial_idea.strip(),
        raw_notes=[payload.initial_idea.strip()] if payload.initial_idea.strip() else [],
    )
    model = payload.model.strip() or DEFAULT_MODEL
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO projects
                (id, owner, name, initial_idea, model, stage, requirements_json,
                 document_markdown, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?)
            """,
            (
                project_id,
                owner,
                payload.name.strip(),
                payload.initial_idea.strip(),
                model,
                requirements.stage,
                requirements.model_dump_json(),
                created,
                created,
            ),
        )
    return get_project(owner, project_id)


def list_projects(owner: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM projects WHERE owner = ? ORDER BY updated_at DESC",
            (owner,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_project(owner: str, project_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ? AND owner = ?",
            (project_id, owner),
        ).fetchone()
    return dict(row) if row else None


def save_project(
    owner: str,
    project_id: str,
    requirements: Requirements,
    document_markdown: str,
    *,
    llm_warning: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            """
            UPDATE projects
            SET name = ?, stage = ?, requirements_json = ?, document_markdown = ?,
                llm_warning = ?, updated_at = ?
            WHERE id = ? AND owner = ?
            """,
            (
                requirements.project_name or "名称未定",
                requirements.stage,
                requirements.model_dump_json(),
                document_markdown,
                llm_warning,
                now_iso(),
                project_id,
                owner,
            ),
        )


def add_message(owner: str, project_id: str, role: str, content: str) -> Message:
    created = now_iso()
    with connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM projects WHERE id = ? AND owner = ?",
            (project_id, owner),
        ).fetchone()
        if not exists:
            raise KeyError("Project not found")
        cursor = conn.execute(
            "INSERT INTO messages (project_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (project_id, role, content, created),
        )
        message_id = int(cursor.lastrowid)
    return Message(id=message_id, role=role, content=content, created_at=created)


def get_messages(owner: str, project_id: str, limit: int = 100) -> list[Message]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM (
                SELECT id, role, content, created_at
                FROM messages
                WHERE project_id = ?
                  AND EXISTS (
                    SELECT 1 FROM projects
                    WHERE projects.id = messages.project_id AND projects.owner = ?
                  )
                ORDER BY id DESC LIMIT ?
            ) ORDER BY id
            """,
            (project_id, owner, limit),
        ).fetchall()
    return [Message.model_validate(dict(row)) for row in rows]


def parse_requirements(project: dict) -> Requirements:
    return Requirements.model_validate(json.loads(project["requirements_json"]))


def list_owners() -> list[dict]:
    """代理操作の対象にできる利用者。プロジェクト数と最終更新を添える。"""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT owner, COUNT(*) AS projects, MAX(updated_at) AS last_updated
            FROM projects
            GROUP BY owner
            ORDER BY MAX(updated_at) DESC
            """
        ).fetchall()
    return [
        {
            "username": row["owner"],
            "projects": row["projects"],
            "last_updated": row["last_updated"],
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# 参考資料（添付ファイル）
# 本文そのものはファイルに置き、DBには要約だけを持つ。
# 会話のたびに全文を送らないための分け方（app/attachments.py の冒頭に理由）。
# ---------------------------------------------------------------------------

def add_attachment(
    project_id: str,
    attachment_id: str,
    filename: str,
    stored_path: str,
    filesize: int,
    summary: str,
    extract_note: str = "",
) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO attachments
               (id, project_id, filename, stored_path, filesize, summary, extract_note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (attachment_id, project_id, filename, stored_path, filesize, summary, extract_note, now),
        )
    return {
        "id": attachment_id, "project_id": project_id, "filename": filename,
        "stored_path": stored_path, "filesize": filesize, "summary": summary,
        "extract_note": extract_note, "created_at": now,
    }


def list_attachments(project_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM attachments WHERE project_id = ? ORDER BY created_at",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_attachment(project_id: str, attachment_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM attachments WHERE project_id = ? AND id = ?",
            (project_id, attachment_id),
        ).fetchone()
    return dict(row) if row else None


def delete_attachment(project_id: str, attachment_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM attachments WHERE project_id = ? AND id = ?",
            (project_id, attachment_id),
        )
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# 1.1.0: 小さな共通の読み書き（app/studio.py から使う）
# ---------------------------------------------------------------------------

def rows(sql: str, args: tuple = ()) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    with connect() as conn:
        r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql: str, args: tuple = ()) -> int:
    """書き込む。戻り値は、足したときは新しい番号、ほかは変わった行の数。"""
    with connect() as conn:
        cur = conn.execute(sql, args)
        return int(cur.lastrowid) if sql.lstrip().upper().startswith("INSERT") else cur.rowcount


def log_event(project_id: str, who: str, action: str, detail: str = "") -> None:
    run("INSERT INTO events (project_id, at, who, action, detail) VALUES (?,?,?,?,?)", (project_id, now_iso(), who, action, detail[:500]))


def take_ai(owner: str, limit: int, n: int = 1) -> bool:
    """今日の AI の回数を n 回ぶん使う。足りなければ1回も使わずに False。"""
    if limit <= 0:
        return True
    day = now_iso()[:10]
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO ai_use (day, owner, n) VALUES (?,?,0)", (day, owner))
        return conn.execute("UPDATE ai_use SET n = n + ? WHERE day = ? AND owner = ? AND n + ? <= ?", (n, day, owner, n, limit)).rowcount == 1
