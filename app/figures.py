"""図を SVG で描く（1.1.0）。画面・PDF のどちらでも同じ図が出るように、ブラウザの部品に頼らない。"""
from __future__ import annotations

import html
import unicodedata

from .models import BusinessFlow, Requirements, SequenceCase

INK, SUB, LINE, BOX, HEAD, WARN = "#17324d", "#56707f", "#7fa3b0", "#ffffff", "#e6f5f5", "#9b5a14"
FONT = "'Noto Sans CJK JP','Noto Sans JP','Yu Gothic','Hiragino Kaku Gothic ProN',sans-serif"


def _w(ch: str) -> float:
    return 1.0 if unicodedata.east_asian_width(ch) in "WFA" else 0.56


def wrap(text: str, width: float, size: float, limit: int = 4) -> list[str]:
    out, cur, n = [], "", 0.0
    for ch in " ".join(str(text).split()):
        w = _w(ch) * size
        if n + w > width and cur:
            out.append(cur); cur, n = "", 0.0
        cur += ch; n += w
    if cur:
        out.append(cur)
    if len(out) > limit:
        out = out[:limit]; out[-1] = out[-1][:-1] + "…"
    return out or [""]


def _text(x: float, y: float, lines: list[str], size: float, color: str = INK, anchor: str = "middle", weight: str = "") -> str:
    b = f' font-weight="{weight}"' if weight else ""
    return "".join(f'<text x="{x:.1f}" y="{y + i * size * 1.4:.1f}" font-size="{size}" fill="{color}" text-anchor="{anchor}"{b}>{html.escape(t)}</text>' for i, t in enumerate(lines))


def _svg(w: float, h: float, body: str, label: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="100%" style="max-width:{w:.0f}px" role="img" aria-label="{html.escape(label, True)}" font-family="{FONT}">'
            f'<rect width="{w:.0f}" height="{h:.0f}" fill="#fff"/>{body}</svg>')


def _arrow(x: float, y: float, d: str) -> str:
    p = {"down": f"{x-4.5},{y-7} {x+4.5},{y-7} {x},{y}", "right": f"{x-7},{y-4.5} {x-7},{y+4.5} {x},{y}", "left": f"{x+7},{y-4.5} {x+7},{y+4.5} {x},{y}"}[d]
    return f'<polygon points="{p}" fill="{LINE}"/>'


def flow_svg(flow: BusinessFlow) -> str:
    """だれが、を縦の列に。上から下へ進む。"""
    actors = list(dict.fromkeys(s.actor.strip() or "担当" for s in flow.steps))[:6]
    W, top, no = 760.0, 40.0, 26.0; lane = (W - no) / len(actors); bw = min(lane - 16, 190.0); y = top + 14; body, prev = "", None
    rows = []
    for i, s in enumerate(flow.steps):
        a = s.actor.strip() or "担当"; c = no + lane * ((actors.index(a) if a in actors else len(actors) - 1) + 0.5)
        t = wrap(s.action, bw - 16, 12); o = wrap("残る物：" + s.output, bw - 16, 10, 2) if s.output else []; q = wrap("◇ " + s.condition, min(lane - 6, 220), 10, 3) if s.condition else []
        h = 14 + len(t) * 16.8 + len(o) * 14; rows.append((i, c, y, h, t, o, q)); y += h + len(q) * 14 + (8 if q else 0) + 24
    H = y - 6
    for k, a in enumerate(actors):
        x = no + lane * k
        body += f'<rect x="{x:.1f}" y="0" width="{lane:.1f}" height="{H:.1f}" fill="{"#fbfdfd" if k % 2 else "#f4fafa"}" stroke="#dcebed"/><rect x="{x:.1f}" y="0" width="{lane:.1f}" height="28" fill="{HEAD}" stroke="#cfe3e6"/>' + _text(x + lane / 2, 19, wrap(a, lane - 10, 12, 1), 12, weight="700")
    for i, c, y0, h, t, o, q in rows:
        if prev:
            pc, pb = prev; mid = y0 - 12
            body += f'<path d="M{pc:.1f},{pb:.1f} V{mid:.1f} H{c:.1f} V{y0:.1f}" fill="none" stroke="{LINE}" stroke-width="1.6"/>' + _arrow(c, y0, "down")
        body += f'<rect x="{c - bw / 2:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="7" fill="{BOX}" stroke="#2d8f98" stroke-width="1.3"/>'
        body += _text(13, y0 + 18, [str(i + 1)], 11, SUB) + _text(c, y0 + 19, t, 12) + _text(c, y0 + 19 + len(t) * 16.8, o, 10, SUB)
        if q:
            body += "".join(f'<rect x="{c - min(lane - 6, 224) / 2:.1f}" y="{y0 + h + 3:.1f}" width="{min(lane - 6, 224):.1f}" height="{len(q) * 14 + 5:.1f}" fill="#fff8e8"/>' for _ in (0,)) + _text(c, y0 + h + 14, q, 10, WARN)
        prev = (c, y0 + h + (len(q) * 14 + 8 if q else 0))
    return _svg(W, H, body, flow.name)


def sequence_svg(case: SequenceCase) -> str:
    who = list(dict.fromkeys(x for s in case.steps for x in (s.frm.strip(), s.to.strip()) if x))[:7]
    W = 760.0; lane = W / max(1, len(who)); y = 58.0; body = ""; H = y + len(case.steps) * 40 + 10
    for k, a in enumerate(who):
        x = lane * (k + 0.5)
        body += f'<line x1="{x:.1f}" y1="36" x2="{x:.1f}" y2="{H - 4:.1f}" stroke="#c4d8dd" stroke-dasharray="4 4"/><rect x="{x - min(lane - 10, 150) / 2:.1f}" y="4" width="{min(lane - 10, 150):.1f}" height="32" rx="6" fill="{HEAD}" stroke="#9cc7cc"/>' + _text(x, 24, wrap(a, min(lane - 16, 142), 12, 1), 12, weight="700")
    for i, s in enumerate(case.steps):
        a, b = s.frm.strip(), s.to.strip()
        if a not in who or b not in who:
            continue
        x1, x2 = lane * (who.index(a) + 0.5), lane * (who.index(b) + 0.5); msg = f"{i + 1}. {s.message}"
        if x1 == x2:
            body += f'<path d="M{x1:.1f},{y + 2:.1f} h26 v14 h-20" fill="none" stroke="{LINE}" stroke-width="1.6"/>' + _arrow(x1 + 2, y + 16, "left")
            right = x1 + 34 + sum(_w(c) for c in msg) * 11 > W
            body += _text(x1 - 6 if right else x1 + 32, y + 8, wrap(msg, 260, 11, 2), 11, anchor="end" if right else "start")
        else:
            body += f'<line x1="{x1:.1f}" y1="{y + 10:.1f}" x2="{x2:.1f}" y2="{y + 10:.1f}" stroke="{LINE}" stroke-width="1.6"/>' + _arrow(x2, y + 10, "right" if x2 > x1 else "left")
            m = min(max((x1 + x2) / 2, 90), W - 90); body += _text(m, y + 4, wrap(msg, max(abs(x2 - x1) - 14, 170), 11, 1), 11)
        y += 40
    return _svg(W, H, body, case.name)


def architecture_svg(req: Requirements) -> str:
    a = req.architecture; W = 760.0
    cols = [[("使う人", x) for x in (req.target_users[:5] or ["利用者（未定）"])], [("画面", a.frontend or "未定")], [("処理", a.backend or "未定")],
            [("データ", a.database or "未定")] + [("外部", x.name) for x in req.integrations if x.status != "rejected"][:5]]
    H = max(len(c) for c in cols) * 66 + 20.0; cw = W / 4; bw = cw - 38; body = ""; pos = []
    for k, col in enumerate(cols):
        y0 = (H - len(col) * 66) / 2; pos.append([])
        for i, (cap, name) in enumerate(col):
            x, y = cw * k + 19, y0 + i * 66 + 6; pos[-1].append((x, y + 27))
            body += f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="54" rx="8" fill="{HEAD if k else "#f4f7fb"}" stroke="#9cc7cc"/>' + _text(x + bw / 2, y + 14, [cap], 9, SUB) + _text(x + bw / 2, y + 30, wrap(name, bw - 12, 11, 2), 11)
    for k in range(3):
        for x1, y1 in pos[k]:
            for x2, y2 in pos[k + 1]:
                body += f'<path d="M{x1 + bw:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}" stroke="{LINE}" stroke-width="1.4" fill="none"/>' + _arrow(x2, y2, "right")
    return _svg(W, H, body, "システム構成")


def entity_svg(req: Requirements) -> str:
    es = req.data_entities[:12]; W, cw, y, body, rowh = 760.0, 760.0 / 3, 8.0, "", 0.0
    for i, e in enumerate(es):
        if i % 3 == 0 and i:
            y += rowh + 14; rowh = 0.0
        x = cw * (i % 3) + 6; w = cw - 12; fs = [(f.name, f.type, f.required) for f in e.fields] or [(k, "", False) for k in e.key_fields]; more = len(fs) - 10; fs = fs[:10]
        h = 30 + max(1, len(fs) + (more > 0)) * 17 + 6; rowh = max(rowh, h)
        body += f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" fill="#fff" stroke="#9cc7cc"/><rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="25" rx="6" fill="{HEAD}"/>' + _text(x + 10, y + 17, wrap(e.name, w - 20, 12, 1), 12, anchor="start", weight="700")
        for j, (n, t, r) in enumerate(fs or [("項目は未定", "", False)]):
            body += _text(x + 10, y + 42 + j * 17, wrap(("＊" if r else "") + n, w * 0.62, 11, 1), 11, anchor="start") + (_text(x + w - 8, y + 42 + j * 17, wrap(t, w * 0.34, 10, 1), 10, SUB, "end") if t else "")
        if more > 0:
            body += _text(x + 10, y + 42 + 10 * 17, [f"ほか {more} 項目"], 10, SUB, "start")
    return _svg(W, y + rowh + 8, body, "データの一覧")
