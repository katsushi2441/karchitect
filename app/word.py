"""設計書を Word（.docx）にする（1.1.0）。表紙・改版の記録・目次・章・ページ番号。会社名・ロゴ・色は設定から。
図は Word には入れず、同じ中身を表にして入れる（Word の上で直せるように）。図そのものは PDF に入る。"""
from __future__ import annotations

import io
import re
from datetime import date

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .models import Requirements

FONT = "Yu Gothic"
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _font(style, size: float, color: str = "", bold: bool | None = None) -> None:
    style.font.name = FONT; style.font.size = Pt(size)
    rpr = style.element.get_or_add_rPr(); f = rpr.find(qn("w:rFonts"))
    if f is None:
        f = OxmlElement("w:rFonts"); rpr.append(f)
    for k in list(f.attrib):
        del f.attrib[k]
    for k in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        f.set(qn(k), FONT)
    if color:
        style.font.color.rgb = RGBColor.from_string(color)
    if bold is not None:
        style.font.bold = bold


def _field(par, code: str, text: str = "") -> None:
    run = par.add_run()
    lines = text.split("\n")
    for kind, val in [("begin", ""), ("instr", code), ("separate", "")] + [x for i, t in enumerate(lines) for x in ([("br", "")] if i else []) + [("text", t)]] + [("end", "")]:
        if kind == "instr":
            e = OxmlElement("w:instrText"); e.set(qn("xml:space"), "preserve"); e.text = val
        elif kind == "br":
            e = OxmlElement("w:br")
        elif kind == "text":
            e = OxmlElement("w:t"); e.text = val
        else:
            e = OxmlElement("w:fldChar"); e.set(qn("w:fldCharType"), kind)
        run._r.append(e)


def _shade(cell, color: str) -> None:
    e = OxmlElement("w:shd"); e.set(qn("w:val"), "clear"); e.set(qn("w:color"), "auto"); e.set(qn("w:fill"), color); cell._tc.get_or_add_tcPr().append(e)


def _table(doc, rows: list[list[str]], color: str, widths: list[float] | None = None) -> None:
    n = max(len(r) for r in rows); t = doc.add_table(rows=len(rows), cols=n); t.style = "Table Grid"; t.autofit = False
    if widths is None:      # 中身の長さに合わせて幅を配る
        w = [min(26, max(4, max(len(x) for r in rows for x in (r[i] if i < len(r) else "").split("\n")))) for i in range(n)]; widths = [17.0 * x / sum(w) for x in w]
    for j in range(n):
        t.columns[j].width = Cm(widths[j])
    mar = OxmlElement("w:tblCellMar")
    for side, w in (("top", 60), ("left", 100), ("bottom", 60), ("right", 100)):
        e = OxmlElement(f"w:{side}"); e.set(qn("w:w"), str(w)); e.set(qn("w:type"), "dxa"); mar.append(e)
    pr = t._tbl.tblPr; look = pr.find(qn("w:tblLook"))
    pr.append(mar) if look is None else look.addprevious(mar)
    for i, r in enumerate(rows):
        for j in range(n):
            c = t.cell(i, j); c.width = Cm(widths[j]); p = c.paragraphs[0]; p.paragraph_format.space_after = Pt(0); p.paragraph_format.line_spacing = 1.2
            run = p.add_run(_BAD.sub("", r[j] if j < len(r) else "")); run.font.size = Pt(9); run.bold = i == 0 or None
            if i == 0:
                _shade(c, color)
        trpr = t.rows[i]._tr.get_or_add_trPr(); e = OxmlElement("w:cantSplit"); trpr.append(e)
        if i == 0:
            trpr.append(OxmlElement("w:tblHeader"))
    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def _plain(x: str) -> str:
    x = re.sub(r"<br\s*/?>", "\n", x.replace("\\|", "|")); x = re.sub(r"`([^`]*)`", r"\1", x)
    return re.sub(r"\*\*(.+?)\*\*", r"\1", x).strip()


def _figure(doc, block: str, req: Requirements, color: str) -> None:
    k = re.search(r"%% kar:(\w+)(?::(\S+))?", block)
    if not k:
        for line in block.split("\n"):
            doc.add_paragraph(line)
    elif k.group(1) == "seq":
        for s in (x for x in req.sequences if x.id == k.group(2)):
            _table(doc, [["番号", "だれ（何）から", "だれ（何）へ", "渡すもの・すること"]] + [[str(i), a.frm, a.to, a.message] for i, a in enumerate(s.steps, 1)], color)
    elif k.group(1) == "arch":
        a = req.architecture
        _table(doc, [["役目", "使うもの"], ["使う人", "、".join(req.target_users) or "未定"], ["画面", a.frontend or "未定"], ["処理", a.backend or "未定"], ["データ", a.database or "未定"],
                     ["外部とのつなぎ", "、".join(x.name for x in req.integrations if x.status != "rejected") or "なし、または未定"]], color, [4, 13])
    # flow はすぐ下に同じ中身の表がある。class は「フィールド定義」の表がある


def build_docx(markdown_text: str, req: Requirements, profile: dict, logo: bytes | None, history: list[list[str]], heading: str = "システム設計書", state: str = "") -> bytes:
    color = (profile.get("color") or "#0b7285").lstrip("#").upper(); color = color if re.fullmatch(r"[0-9A-F]{6}", color) else "0B7285"
    tint = "".join(f"{int(255 - (255 - int(color[i:i + 2], 16)) * 0.12):02X}" for i in (0, 2, 4))
    doc = Document(); s = doc.sections[0]; s.page_width, s.page_height = Cm(21), Cm(29.7); s.left_margin = s.right_margin = Cm(2); s.top_margin = Cm(2.2); s.bottom_margin = Cm(2)
    _font(doc.styles["Normal"], 10.5); doc.styles["Normal"].paragraph_format.space_after = Pt(6)
    for name, size in (("Title", 26), ("Heading 1", 16), ("Heading 2", 13), ("Heading 3", 11.5)):
        _font(doc.styles[name], size, color, True)
    company = profile.get("company", "").strip(); title = (req.project_name or "名称未定")
    # 表紙
    if logo:
        try:
            doc.add_picture(io.BytesIO(logo), height=Cm(1.6))
        except Exception:      # 読めないロゴで設計書の書き出しを止めない
            pass
    for _ in range(5):
        doc.add_paragraph()
    p = doc.add_paragraph(style="Title"); p.add_run(_BAD.sub("", title))
    p = doc.add_paragraph(); r = p.add_run(heading); r.font.size = Pt(18); r.bold = True
    for _ in range(3):
        doc.add_paragraph()
    rows = [["項目", "内容"], ["日付", date.today().strftime("%Y年%-m月%-d日")]] + ([["状態", state]] if state else []) + [[a, profile[k]] for a, k in (("作成", "company"), ("担当", "person"), ("住所", "address"), ("連絡先", "contact")) if profile.get(k, "").strip()]
    _table(doc, rows, tint, [4, 13])
    if profile.get("note", "").strip():
        doc.add_paragraph(_BAD.sub("", profile["note"]))
    doc.add_page_break()
    doc.add_heading("改版の記録", 1); _table(doc, [["版", "日付", "内容", "作成", "社内の確認", "お客様の確認"]] + (history or [["まだありません", "", "", "", "", ""]]), tint, [1.6, 2.6, 5, 2.4, 2.7, 2.7])
    doc.add_heading("目次", 1); _field(doc.add_paragraph(), 'TOC \\o "1-2" \\h \\z \\u', "\n".join(_BAD.sub("", _plain(x[3:])) for x in markdown_text.split("\n") if x.startswith("## ")))
    p = doc.add_paragraph(); r = p.add_run("（ページ番号を入れるときは、目次を右クリックして「フィールド更新」を押してください）"); r.font.size = Pt(8.5)
    doc.add_page_break()
    # 本文（build_markdown が出す形だけを読む）
    lines = markdown_text.split("\n"); i = 0
    while i < len(lines):
        x = lines[i]
        if x.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            _figure(doc, "\n".join(lines[i + 1:j]), req, tint); i = j + 1; continue
        if x.startswith("|"):
            t = []
            while i < len(lines) and lines[i].startswith("|"):
                if not re.fullmatch(r"\|[\s|:-]+\|?", lines[i]):
                    t.append([_plain(c) for c in re.split(r"(?<!\\)\|", lines[i].strip())[1:-1]])
                i += 1
            if t:
                _table(doc, t, tint)
            continue
        if m := re.match(r"(#{1,4}) (.*)", x):
            if len(m.group(1)) > 1:
                doc.add_heading(_BAD.sub("", _plain(m.group(2))), len(m.group(1)) - 1)
        elif x.startswith("- "):
            doc.add_paragraph(_BAD.sub("", _plain(x[2:])), style="List Bullet")
        elif x.startswith("> "):
            doc.add_paragraph(_BAD.sub("", _plain(x[2:]))).runs[0].italic = True
        elif x.strip():
            doc.add_paragraph(_BAD.sub("", _plain(x)))
        i += 1
    h = s.header.paragraphs[0]; h.text = _BAD.sub("", f"{title}　{heading}"); h.runs[0].font.size = Pt(8.5)
    f = s.footer.paragraphs[0]; f.alignment = WD_ALIGN_PARAGRAPH.CENTER; f.add_run(_BAD.sub("", company + "　" if company else "")).font.size = Pt(8.5); _field(f, "PAGE", "1")
    doc.core_properties.title = f"{title} {heading}"[:250]; doc.core_properties.author = company[:250] or "Kurage Architect"
    out = io.BytesIO(); doc.save(out)
    return out.getvalue()
