"""版・確認・お客様の返事（1.1.0）。AI は使わない。"""
from __future__ import annotations

import hashlib
import json

from .documents import STATUS_JA, customer_view
from .intake import next_id
from .models import OpenQuestion, Requirements

# 項目の種類: (画面の名前, 鍵の頭, 見分ける鍵, 題名, 中身の文)
GROUPS = {
    "functional_requirements": ("機能", "fr", lambda x: x.id, lambda x: x.title, lambda x: "\n".join([x.description, *("・" + a for a in x.acceptance_criteria)]).strip()),
    "non_functional_requirements": ("速さ・安全など", "nf", lambda x: x.category + "/" + x.requirement, lambda x: x.category, lambda x: x.requirement + (f"（目標: {x.target}）" if x.target else "")),
    "business_flows": ("業務の流れ", "bf", lambda x: x.id, lambda x: ("今の業務：" if x.kind == "as_is" else "変えたあと：") + x.name,
                       lambda x: "\n".join(f"{i}. {s.actor}：{s.action}" + (f"〔{s.output}〕" if s.output else "") + (f"（{s.condition}）" if s.condition else "") for i, s in enumerate(x.steps, 1))),
    "screens": ("画面・帳票", "sc", lambda x: x.id, lambda x: ("画面：" if x.kind == "screen" else "帳票：") + x.name, lambda x: x.purpose + ("\n出る項目: " + "、".join(x.items) if x.items else "")),
    "sequences": ("処理の順番", "sq", lambda x: x.id, lambda x: x.name, lambda x: "\n".join(f"{i}. {s.frm} → {s.to}：{s.message}" for i, s in enumerate(x.steps, 1))),
    "integrations": ("外部とのつなぎ", "ig", lambda x: x.name, lambda x: x.name, lambda x: x.purpose),
    "decisions": ("決めたこと", "dc", lambda x: x.id, lambda x: x.topic, lambda x: x.decision),
    "open_questions": ("決まっていないこと", "oq", lambda x: x.id, lambda x: x.question, lambda x: x.answer),
}
PLAIN = {"in_scope": "今回やること", "out_of_scope": "今回やらないこと", "constraints": "決まり・制約", "target_users": "使う人", "assumptions": "仮に決めたこと"}
SCALARS = {"purpose": "目的", "summary": "要約", "background": "背景"}


def digest(req_json: str) -> str:
    return hashlib.sha256(json.dumps(json.loads(req_json), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def item_key(name: str, x) -> str:
    raw = GROUPS[name][2](x)
    return f"{GROUPS[name][1]}:" + (raw if len(raw) <= 40 and "/" not in raw else hashlib.sha256(raw.encode()).hexdigest()[:16])


def review_items(req: Requirements, audience: str = "customer") -> list[dict]:
    """お客様に1つずつ確かめていただく項目。未決事項は、答えていただく項目。"""
    r = customer_view(req) if audience == "customer" else req
    out = []
    for name, (label, _, _, title, body) in GROUPS.items():
        for x in getattr(r, name):
            if name == "open_questions":
                if x.status == "answered":
                    continue
                out.append({"key": item_key(name, x), "group": label, "title": title(x), "body": "", "ask": "answer", "status": STATUS_JA[x.status], "blocking": x.importance == "blocking"})
            elif x.status != "rejected":
                out.append({"key": item_key(name, x), "group": label, "title": title(x), "body": body(x), "ask": "ok", "status": STATUS_JA[x.status], "blocking": False})
    return out


def diff(old: Requirements, new: Requirements) -> list[dict]:
    """2つの版の違い。項目ごとに、足した・消した・変えた。"""
    out = []

    def add(group, title, change, before="", after=""):
        out.append({"group": group, "title": title, "change": change, "before": before, "after": after})

    for k, label in SCALARS.items():
        a, b = getattr(old, k), getattr(new, k)
        if a != b:
            add(label, label, "変更" if a and b else ("追加" if b else "削除"), a, b)
    for k, label in PLAIN.items():
        a, b = getattr(old, k), getattr(new, k)
        for x in b:
            if x not in a:
                add(label, x, "追加", "", x)
        for x in a:
            if x not in b:
                add(label, x, "削除", x, "")
    for name, (label, _, _, title, body) in GROUPS.items():
        a, b = {item_key(name, x): x for x in getattr(old, name)}, {item_key(name, x): x for x in getattr(new, name)}
        for k, x in b.items():
            if k not in a:
                add(label, title(x), "追加", "", body(x))
                continue
            p = a[k]; pt, nt = title(p) + "\n" + body(p), title(x) + "\n" + body(x)
            if pt != nt:
                add(label, title(x), "変更", pt.strip(), nt.strip())
            elif p.status != x.status:
                add(label, title(x), "状態", STATUS_JA[p.status], STATUS_JA[x.status])
        for k, x in a.items():
            if k not in b:
                add(label, title(x), "削除", body(x) or title(x), "")
    ea, eb = {x.name: x for x in old.data_entities}, {x.name: x for x in new.data_entities}
    show = lambda e: "、".join(f.name for f in e.fields) or "、".join(e.key_fields)
    for k in eb.keys() - ea.keys():
        add("データ", k, "追加", "", show(eb[k]))
    for k in ea.keys() - eb.keys():
        add("データ", k, "削除", show(ea[k]), "")
    for k in sorted(ea.keys() & eb.keys()):
        if show(ea[k]) != show(eb[k]):
            add("データ", k, "変更", show(ea[k]), show(eb[k]))
    return out


def apply_responses(current: Requirements, version: Requirements, responses: list[dict]) -> tuple[Requirements, dict]:
    """お客様の返事を、いまの要件に反映する。版のあとで中身を変えた項目は、確認済みにしない（もう一度見ていただく）。"""
    r = current.model_copy(deep=True); n = {"confirmed": 0, "answered": 0, "questions": 0, "changed": 0}
    old = {item_key(name, x): (name, x) for name in GROUPS for x in getattr(version, name)}
    now = {item_key(name, x): (name, x) for name in GROUPS for x in getattr(r, name)}
    for a in responses:
        k = a["item_key"]
        if k not in old:
            continue
        name, before = old[k]; label, _, _, title, body = GROUPS[name]; cur = now.get(k, (None, None))[1]
        src = f"第{a['no']}版への返事・{a['who']}"
        if name == "open_questions":
            if a["verdict"] == "answer" and a["comment"].strip() and cur is not None:
                cur.answer, cur.status, cur.answered_by, cur.source = a["comment"].strip(), "answered", "customer", src; n["answered"] += 1
            continue
        if a["verdict"] == "ok":
            if cur is not None and title(cur) + body(cur) == title(before) + body(before):
                cur.status = "confirmed"; n["confirmed"] += 1
            else:
                n["changed"] += 1
        elif a["verdict"] == "ng":
            if cur is not None and cur.status == "confirmed":
                cur.status = "proposed" if name == "decisions" else "draft"
            r.open_questions.append(OpenQuestion(id=next_id("Q", r.open_questions), question=f"「{title(before)}」へのご指摘：{a['comment'].strip() or '（内容の記入なし）'}", category="お客様の指摘", importance="blocking", source=src)); n["questions"] += 1
    r.revision += 1
    return r, n
