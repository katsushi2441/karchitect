"""AI の窓口（MCP・読むだけ）: POST /mcp（2026-12-05）。"""
from pathlib import Path

from fastapi.testclient import TestClient

from app import config, db
from app.main import app

TOK = "t" * 40
HEADERS = {"X-KArchitect-Token": "test-secret", "X-KArchitect-User": "alice"}


def _setup(tmp_path: Path, monkeypatch, token: str = TOK) -> None:
    test_db = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", test_db)
    monkeypatch.setattr(db, "DB_PATH", test_db)
    monkeypatch.setattr("app.main.DATA_DIR", tmp_path)
    monkeypatch.setattr("app.main.INTERNAL_TOKEN", "test-secret")
    monkeypatch.setattr("app.main.MCP_TOKEN", token)
    monkeypatch.setattr("app.main.MCP_USER", "alice")


def test_mcp_closed_without_token(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch, token="")
    with TestClient(app) as client:
        assert client.post("/mcp", json={"cmd": "projects"}, headers={"X-KArchitect-MCP-Token": "x"}).status_code == 404


def test_mcp_read_only(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.post("/mcp", json={"cmd": "projects"}, headers={"X-KArchitect-MCP-Token": "x" * 40}).status_code == 401
        h = {"X-KArchitect-MCP-Token": TOK}
        p = client.post("/api/projects", json={"name": "受注管理", "initial_idea": "受注を1画面で"}, headers=HEADERS).json()
        req = p["requirements"]
        req["open_questions"] = [
            {"id": "Q-1", "question": "任意の質問", "importance": "optional"},
            {"id": "Q-2", "question": "先に決める質問", "importance": "blocking"},
            {"id": "Q-3", "question": "答えた質問", "importance": "blocking", "status": "answered"},
        ]
        req["functional_requirements"] = [{"id": "FR-1", "title": "受注を登録する", "priority": "P0"}]
        assert client.put(f"/api/projects/{p['id']}/requirements", json=req, headers=HEADERS).status_code == 200
        rows = client.post("/mcp", json={"cmd": "projects"}, headers=h).json()
        assert [r["id"] for r in rows] == [p["id"]]
        q = client.post("/mcp", json={"cmd": "questions", "args": {"project_id": p["id"]}}, headers=h).json()
        assert [x["id"] for x in q["open_questions"]] == ["Q-2", "Q-1"]
        d = client.post("/mcp", json={"cmd": "project", "args": {"project_id": p["id"]}, "agent": "Claude"}, headers=h).json()
        assert d["functional_requirements"][0]["title"] == "受注を登録する" and d["open_questions_count"] == 2
        assert "messages" not in d and "document_markdown" not in d
        assert client.post("/mcp", json={"cmd": "project", "args": {"project_id": "../x"}}, headers=h).status_code == 400
        assert client.post("/mcp", json={"cmd": "project", "args": {"project_id": "0" * 12}}, headers=h).status_code == 404
        assert client.post("/mcp", json={"cmd": "finalize"}, headers=h).status_code == 400
        assert (tmp_path / "mcp_log.jsonl").read_text(encoding="utf-8").count('"cmd"') == 5
