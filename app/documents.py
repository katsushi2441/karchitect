from __future__ import annotations

import html
import json
import re
from pathlib import Path

import markdown
from weasyprint import HTML, default_url_fetcher

from . import figures
from .config import TEMPLATES_DIR
from .engine import completeness
from .models import Requirements
from .policies import design_policy_warnings


STATUS_JA = {"draft": "提案（確認待ち）", "confirmed": "確認済み", "rejected": "採用しない", "proposed": "提案（確認待ち）", "open": "未回答", "answered": "回答あり", "deferred": "あとで決める"}
WEIGHT_JA = {"blocking": "先に決める", "important": "大事", "optional": "あとでもよい"}
BY_JA = {"ai": "（AIが記入。まだお客様の答えではありません）", "customer": "（お客様の回答）", "staff": "（担当が記入）"}


def customer_view(req: Requirements) -> Requirements:
    """お客様に見せる形。社内のメモ・リスクの見立て・元の発言（だれが何と言ったか）・採用しない項目を外す。"""
    r = req.model_copy(deep=True)
    r.raw_notes, r.flow_notes, r.risks, r.stakeholders = [], [], [], []
    for name in ("functional_requirements", "non_functional_requirements", "integrations", "business_flows", "screens", "sequences"):
        setattr(r, name, [x for x in getattr(r, name) if x.status != "rejected"])
    for x in [*r.functional_requirements, *r.business_flows, *r.screens, *r.decisions, *r.open_questions]:
        x.source = ""
    for q in r.open_questions:
        if q.answered_by == "ai":      # AI の仮の答えは、お客様には「まだ決まっていないこと」として聞く
            q.status, q.answer, q.answered_by = "open", "", ""
    return r


def _bullets(items: list[str], empty: str = "未定") -> str:
    return "\n".join(f"- {item}" for item in items) if items else f"- {empty}"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    head = "| " + " | ".join(headers) + " |"
    separator = "| " + " | ".join("---" for _ in headers) + " |"
    body = [
        "| " + " | ".join(str(cell).replace("|", "｜").replace("\n", "<br>") for cell in row) + " |"
        for row in rows
    ]
    return "\n".join([head, separator, *body])


def _entity_field_names(entity) -> list[str]:
    """概要表に出す項目名。詳細定義があればそちらを、無ければ従来のkey_fieldsを使う。"""
    if entity.fields:
        return [field.name for field in entity.fields]
    return list(entity.key_fields)


def _entity_field_tables(req) -> str:
    """エンティティごとのフィールド詳細定義。実装できる粒度で出す。

    fields が空のエンティティは表を出さない（従来どおり概要表だけになる）。
    """
    blocks: list[str] = []
    for entity in req.data_entities:
        if not entity.fields:
            continue
        rows = [
            [
                field.name,
                field.code or "—",
                field.type or "—",
                "必須" if field.required else "任意",
                "<br>".join(field.options) or "—",
                field.default or "—",
                field.reference or "—",
                field.note or "—",
            ]
            for field in entity.fields
        ]
        blocks.append(
            f"#### {entity.name}\n\n"
            + _table(
                ["フィールド名", "フィールドコード", "型", "必須", "選択肢", "初期値", "参照先", "備考"],
                rows,
            )
        )
    if not blocks:
        return "フィールドの詳細定義はまだありません。"
    return "\n\n".join(blocks)


def _safe_mermaid(value: str) -> str:
    return re.sub(r'["\[\]{}()]', "", value).strip()[:50] or "未定"


def _flow_section(req: Requirements) -> str:
    if not req.business_flows:
        return "業務の流れは、まだ整理していません。"
    out = []
    for kind, head in (("as_is", "今の業務"), ("to_be", "変えたあとの業務")):
        for f in (x for x in req.business_flows if x.kind == kind and x.status != "rejected"):
            rows = [[str(i), s.actor, s.action, s.output or "—", s.condition or "—"] for i, s in enumerate(f.steps, 1)]
            out.append(f"### {head}：{f.name}\n\n状態: {STATUS_JA[f.status]}" + (f"\n\n困りごと: {f.problem}" if f.problem else "") + f"\n\n```mermaid\n{flow_mermaid(f)}\n```\n\n" + _table(["番号", "だれが", "何をする", "使う物・残る物", "分かれ道"], rows))
    return "\n\n".join(out) or "業務の流れは、まだ整理していません。"


def flow_mermaid(f) -> str:
    out = ["flowchart TD", f"    %% kar:flow:{f.id}"]
    for i, s in enumerate(f.steps, 1):
        out.append(f'    S{i}["{i}. {_safe_mermaid(s.actor)}：{_safe_mermaid(s.action)}"]' + (f"\n    S{i - 1} --> S{i}" if i > 1 else ""))
    return "\n".join(out)


def _screen_section(req: Requirements) -> str:
    out = []
    for kind, head in (("screen", "画面"), ("report", "帳票")):
        xs = [x for x in req.screens if x.kind == kind and x.status != "rejected"]
        if xs:
            out.append(f"### {head}の一覧\n\n" + _table(["ID", "名前", "使う人", "何のため", "出る項目", "機能要件", "状態"], [[x.id, x.name, "、".join(x.users) or "—", x.purpose or "—", "、".join(x.items) or "未定", "、".join(x.functional_ids) or "—", STATUS_JA[x.status]] for x in xs]))
    return "\n\n".join(out) or "画面と帳票の一覧は、まだ整理していません。"


def sequence_mermaid(c) -> str:
    who = list(dict.fromkeys(x.strip() for s in c.steps for x in (s.frm, s.to) if x.strip())); ids = {w: f"P{i}" for i, w in enumerate(who, 1)}
    out = ["sequenceDiagram", f"    %% kar:seq:{c.id}"] + [f"    participant {ids[w]} as {_safe_mermaid(w)}" for w in who]
    return "\n".join(out + [f"    {ids[s.frm.strip()]}->>{ids[s.to.strip()]}: {_safe_mermaid(s.message).replace(';', ' ').replace('#', ' ')}" for s in c.steps if s.frm.strip() and s.to.strip()])


def _sequence_section(req: Requirements) -> str:
    xs = [x for x in req.sequences if x.status != "rejected"]
    return "\n\n".join(f"### {x.name}\n\n```mermaid\n{sequence_mermaid(x)}\n```" for x in xs) or "処理の順番は、まだ整理していません。"


def architecture_mermaid(req: Requirements) -> str:
    users = req.target_users[:5] or ["利用者未定"]; a = req.architecture
    out = ["flowchart LR", "    %% kar:arch"] + [f'    U{i}["{_safe_mermaid(u)}"]' for i, u in enumerate(users, 1)]
    out += [f'    WEB["{_safe_mermaid(a.frontend or "画面（未定）")}"]', f'    API["{_safe_mermaid(a.backend or "処理（未定）")}"]', f'    DB[("{_safe_mermaid(a.database or "データ（未定）")}")]']
    ext = [x for x in req.integrations if x.status != "rejected"][:5]
    out += [f'    X{i}["{_safe_mermaid(x.name)}"]' for i, x in enumerate(ext, 1)] + [f"    U{i} --> WEB" for i in range(1, len(users) + 1)] + ["    WEB --> API", "    API --> DB"] + [f"    API --> X{i}" for i in range(1, len(ext) + 1)]
    return "\n".join(out)


def build_markdown(req: Requirements, audience: str = "staff", heading: str = "") -> str:
    if audience == "customer":
        req = customer_view(req)
    inside = audience != "customer"
    return re.sub(r"\n{3,}", "\n\n", _markdown(req, inside, heading)).strip() + "\n"


def _markdown(req: Requirements, inside: bool, heading: str) -> str:
    policy_warnings = design_policy_warnings(req)
    policy_report = "\n".join(
        f"- **{item.title}**: {item.detail}  \n  対応: {item.recommendation}"
        for item in policy_warnings
    ) or "- コード検査で設計目的との矛盾は検出されていません。"
    functional_rows = [
        [
            item.id,
            item.priority,
            item.title,
            item.description or "—",
            "<br>".join(item.acceptance_criteria) or "要確認",
            STATUS_JA[item.status],
        ]
        for item in req.functional_requirements
        if item.status != "rejected"
    ]
    nfr_rows = [
        [item.category, item.requirement, item.target or "要確認", item.priority, STATUS_JA[item.status]]
        for item in req.non_functional_requirements
        if item.status != "rejected"
    ]
    question_rows = [
        [item.id, WEIGHT_JA[item.importance], item.question, (item.answer + BY_JA.get(item.answered_by, "")) if item.answer else "未回答", STATUS_JA[item.status]]
        for item in req.open_questions
    ]
    entity_rows = [
        [
            item.name,
            item.purpose or "—",
            "<br>".join(_entity_field_names(item)) or "要設計",
            "対象" if item.sensitive else "—",
        ]
        for item in req.data_entities
    ]
    entity_detail = _entity_field_tables(req)
    decision_rows = [
        [item.id, item.topic, item.decision, item.rationale or "—", STATUS_JA[item.status]]
        for item in req.decisions
    ]
    risk_rows = [[item.title, item.impact or "要評価", item.mitigation or "要検討"] for item in req.risks]

    return f"""# {req.project_name or "名称未定"} {heading or "システム設計書"}

{f"> Kurage Architect revision {req.revision} / 完成度 {completeness(req)}% / 工程 `{req.stage}`" if inside else "> 「提案（確認待ち）」は、当社からの提案です。確かめていただいてから「確認済み」になります。"}

## 1. 概要

### 1.1 要約

{req.summary or "未定"}

### 1.2 目的

{req.purpose or "未定"}

### 1.3 背景

{req.background or "未定"}

{f"### 1.4 設計ポリシーチェック{chr(10)}{chr(10)}{policy_report}" if inside else ""}

## 2. 利用者とステークホルダー

### 2.1 対象利用者

{_bullets(req.target_users)}

{f"### 2.2 ステークホルダー{chr(10)}{chr(10)}{_bullets(req.stakeholders)}" if inside else ""}

### 2.{3 if inside else 2} ユーザーストーリー

{_bullets(req.user_stories)}

## 3. スコープ

### 3.1 対象

{_bullets(req.in_scope)}

### 3.2 対象外

{_bullets(req.out_of_scope)}

## 4. 機能要件

{_table(["ID", "優先度", "機能", "説明", "受入条件", "状態"], functional_rows) if functional_rows else "機能要件は未定です。"}

## 5. 非機能要件

{_table(["分類", "要件", "目標値", "優先度", "状態"], nfr_rows) if nfr_rows else "非機能要件は未定です。"}

## 6. システム構成

```mermaid
{architecture_mermaid(req)}
```

### 6.1 アーキテクチャ選択

- 方式: {req.architecture.style or "未定"}
- フロントエンド: {req.architecture.frontend or "未定"}
- バックエンド: {req.architecture.backend or "未定"}
- データベース: {req.architecture.database or "未定"}
- インフラ: {req.architecture.infrastructure or "未定"}
- 認証方式: {req.architecture.authentication or "未定"}

## 7. データ設計

{_table(["エンティティ", "目的", "主要フィールド", "機微情報"], entity_rows) if entity_rows else "データエンティティは未定です。"}

### 7.1 フィールド定義

{entity_detail}

{f"```mermaid{chr(10)}classDiagram{chr(10)}    %% kar:class{chr(10)}{_class_diagram(req)}{chr(10)}```" if req.data_entities else ""}

## 8. 外部連携

{_table(["サービス", "目的", "方式", "状態"], [[i.name, i.purpose or "—", i.protocol or "未定", STATUS_JA[i.status]] for i in req.integrations]) if req.integrations else "外部連携はありません、または未定です。"}

## 9. 主要シーケンス

{_sequence_section(req)}

## 10. 制約と仮定

### 10.1 制約

{_bullets(req.constraints)}

### 10.2 仮定

{_bullets(req.assumptions)}

## 11. 設計上の決定

{_table(["ID", "論点", "決定", "理由", "状態"], decision_rows) if decision_rows else "設計上の決定は未登録です。"}

{f"## 12. リスク{chr(10)}{chr(10)}" + (_table(["リスク", "影響", "対策"], risk_rows) if risk_rows else "リスクは未登録です。") if inside else ""}

## {13 if inside else 12}. 未決事項

{_table(["ID", "重さ", "質問", "回答", "状態"], question_rows) if question_rows else "未決事項はありません。"}

## {14 if inside else 13}. 業務の流れ

{_flow_section(req)}

## {15 if inside else 14}. 画面と帳票

{_screen_section(req)}
{INSIDE_TAIL.format(notes=_bullets(req.raw_notes), flows=_bullets(req.flow_notes, "なし")) if inside else ""}
"""


INSIDE_TAIL = """
## 16. 実装・テスト方針

- P0機能から受入条件単位で実装・検証する。
- API、データモデル、権限境界を自動テストする。
- 主要ユーザーストーリーをE2Eテストへ落とし込む。
- 性能・可用性・バックアップの目標値が確定後、非機能テストを追加する。

## 17. 要件メモ（社内）

{notes}

### 業務の流れの話（議事録から）

{flows}
"""


def _class_diagram(req: Requirements) -> str:
    chunks = []
    for entity in req.data_entities[:12]:
        chunks.append(f"    class {_safe_mermaid(entity.name).replace(' ', '_')} {{")
        fields = [(f.name, f.type) for f in entity.fields] or [(k, "") for k in entity.key_fields]
        for name, kind in fields[:12]:      # 型が決まっていない項目は、型を書かない（String と決めつけない）
            chunks.append("      +" + ((_safe_mermaid(kind).replace(" ", "_") + " ") if kind else "") + _safe_mermaid(name).replace(" ", "_"))
        chunks.append("    }")
    return "\n".join(chunks)


_BLOCK = re.compile(r"```mermaid\s*\n(.*?)```", re.DOTALL)


def with_figures(markdown_text: str, req: Requirements | None) -> str:
    """図の下書き（Mermaid）を SVG の絵に置き換える。印の無い古い設計書は、そのまま（画面で Mermaid が描く）。"""
    if req is None:
        return markdown_text
    flows, seqs = {x.id: x for x in req.business_flows}, {x.id: x for x in req.sequences}

    def draw(m: re.Match) -> str:
        k = re.search(r"%% kar:(\w+)(?::(\S+))?", m.group(1))
        svg = ""
        if k and k.group(1) == "flow" and k.group(2) in flows:
            svg = figures.flow_svg(flows[k.group(2)])
        elif k and k.group(1) == "seq" and k.group(2) in seqs:
            svg = figures.sequence_svg(seqs[k.group(2)])
        elif k and k.group(1) == "arch":
            svg = figures.architecture_svg(req)
        elif k and k.group(1) == "class":
            svg = figures.entity_svg(req)
        return f'<div class="figure">{svg}</div>' if svg else m.group(0)

    return _BLOCK.sub(draw, markdown_text)


_TAGS = re.compile(r"<(?!br>)", re.I)


def _only_data(url: str, *args, **kwargs):
    """PDF を作るとき、設計書の中に書かれた外の URL・手元のファイルを読みに行かない。"""
    if url.startswith("data:"):
        return default_url_fetcher(url, *args, **kwargs)
    raise ValueError("blocked")


def render_html(markdown_text: str, title: str, req: Requirements | None = None, brand: str = "") -> str:
    # 要件の文字に HTML が混ざっていても、タグとして動かさない（<br> だけは表の改行に使う）
    parts = re.split(r"(```.*?```)", markdown_text, flags=re.DOTALL)
    safe = "".join(p if p.startswith("```") else _TAGS.sub("&lt;", p) for p in parts)
    body = markdown.markdown(
        with_figures(safe, req),
        extensions=["tables", "fenced_code", "toc", "sane_lists"],
    )
    template = (TEMPLATES_DIR / "design.html").read_text(encoding="utf-8")
    return template.replace("{{TITLE}}", html.escape(title)).replace("{{CONTENT}}", brand + body)


def render_pdf(markdown_text: str, title: str, output: Path, req: Requirements | None = None, brand: str = "") -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    rendered = render_html(markdown_text, title, req, brand)
    HTML(string=rendered, url_fetcher=_only_data).write_pdf(output)
    return output


def requirements_json(req: Requirements) -> str:
    return json.dumps(req.model_dump(mode="json"), ensure_ascii=False, indent=2)
