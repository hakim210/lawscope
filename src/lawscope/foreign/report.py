"""M3 결과 출력: 국가별(하위 항목 → 조문: 번역, 원문) + 국가 × 하위 항목 요약 표 (PROMPT §6.3)."""

from __future__ import annotations

import csv
import html
import io
from pathlib import Path

from .search import ForeignResult

DETAIL_COLUMNS = [("country", "국가"), ("level", "대상 수준"), ("subtopic", "하위 항목"), ("status", "결과"),
                  ("law", "법령"), ("number", "조문 번호"), ("translation", "한국어 번역"), ("original", "원문"),
                  ("warnings", "검사 경고"), ("as_of", "자료 기준(마지막 개정)"), ("note", "비고")]


def detail_rows(res: ForeignResult) -> list[dict]:
    rows = []
    for code, cr in res.countries.items():
        for s in res.plan.subtopics:
            sr = cr.subs.get(s.id)
            base = {"country": cr.country.name_ko, "level": cr.country.level, "subtopic": s.ko}
            if cr.status == "오류" or sr is None:
                rows.append({**base, "status": "오류", "note": cr.error or (sr.note if sr else "")})
                continue
            if not sr.chosen:
                rows.append({**base, "status": sr.status, "note": sr.note})
                continue
            for ch in sr.chosen:
                num = ch.cand.label + ("".join(ch.paragraphs) if ch.paragraphs else "")
                if not ch.cand.label_from_data:
                    num += " (번호 미확인)"
                rows.append({**base, "status": sr.status, "law": cr.law_display(ch.cand.act_path), "number": num,
                             "translation": (ch.translation or "번역 없음") + (f"\n({ch.translation_note})" if ch.translation and ch.translation_note else "") if ch.translation else (ch.translation_note or "번역 없음"),
                             "original": ch.cand.text, "warnings": "\n".join(ch.warnings),
                             "as_of": ch.cand.last_change or "", "note": sr.note})
    return rows


def _md_table(rows, cols) -> str:
    out = ["| " + " | ".join(l for _, l in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(k) or "").replace("|", "\\|").replace("\n", "<br>") for k, _ in cols) + " |")
    return "\n".join(out)


def to_markdown(res: ForeignResult) -> str:
    p = res.plan
    out = [f"# 해외 법령 검색: {p.query}", "",
           f"하위 항목({p.source}): " + " / ".join(f"{s.id} {s.ko}" for s in p.subtopics), ""]
    for code, cr in res.countries.items():
        out += [f"## {cr.country.name_ko}", f"- 대상 수준: {cr.country.level}"]
        if cr.status == "오류":
            out += [f"- **오류**: {cr.error}", ""]
            continue
        if cr.rejected_laws:
            out.append(f"- LLM이 제안했으나 global-law에서 확인되지 않아 제외한 법률: {', '.join(cr.rejected_laws)}")
        for s in p.subtopics:
            sr = cr.subs.get(s.id)
            out.append(f"\n### {s.ko} — {sr.status if sr else '오류'}")
            if sr and sr.note:
                out.append(f"_{sr.note}_")
            for ch in (sr.chosen if sr else []):
                num = ch.cand.label + ("".join(ch.paragraphs) if ch.paragraphs else "")
                out += ["", f"**{cr.law_display(ch.cand.act_path)} {num}**"
                        + ("" if ch.cand.label_from_data else " (번호 미확인)")
                        + (f" · 마지막 개정 반영 {ch.cand.last_change}" if ch.cand.last_change else "")]
                for w in ch.warnings:
                    out.append(f"> {w}")
                out += ["", "번역:", "", "> " + (ch.translation or ch.translation_note or "번역 없음").replace("\n", "\n> "),
                        "", "원문:", "", "> " + ch.cand.text.replace("\n", "\n> ")]
        if cr.caveats:
            out += ["", "<details><summary>자료 범위 안내(global-law)</summary>", ""] + [f"- {c}" for c in cr.caveats[:8]] + ["</details>"]
        out.append("")
    out += ["## 요약 (국가 × 하위 항목)", "", _md_table(res.summary_rows(), res.summary_columns()), ""]
    out += [f"- {f}" for f in res.footer()]
    return "\n".join(out) + "\n"


def to_html(res: ForeignResult) -> str:
    from markdown_it import MarkdownIt

    body = MarkdownIt("commonmark", {"html": True}).enable("table").render(to_markdown(res))
    t = html.escape(f"해외 법령 검색: {res.plan.query}")
    return ("<!doctype html><html lang='ko'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{t}</title><style>body{{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:1100px;"
            "margin:24px auto;padding:0 16px;line-height:1.6}table{border-collapse:collapse}td,th{border:1px solid #bbb;"
            "padding:4px 8px;vertical-align:top}blockquote{margin:6px 0;padding:4px 12px;border-left:3px solid #ccc;"
            "white-space:pre-wrap}</style>" + body + "</html>")


def to_csv(res: ForeignResult) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([l for _, l in DETAIL_COLUMNS])
    for r in detail_rows(res):
        w.writerow([r.get(k) or "" for k, _ in DETAIL_COLUMNS])
    return buf.getvalue()


def to_docx(res: ForeignResult, path: Path) -> Path:
    from docx import Document

    doc = Document()
    doc.add_heading(f"해외 법령 검색: {res.plan.query}", 1)
    doc.add_paragraph("하위 항목: " + " / ".join(s.ko for s in res.plan.subtopics))
    doc.add_heading("요약 (국가 × 하위 항목)", 2)
    cols = res.summary_columns()
    t = doc.add_table(rows=1, cols=len(cols))
    t.style = "Table Grid"
    for i, (_, l) in enumerate(cols):
        t.rows[0].cells[i].text = l
    for r in res.summary_rows():
        cells = t.add_row().cells
        for i, (k, _) in enumerate(cols):
            cells[i].text = str(r.get(k) or "")
    for code, cr in res.countries.items():
        doc.add_heading(cr.country.name_ko, 2)
        doc.add_paragraph(f"대상 수준: {cr.country.level}")
        if cr.status == "오류":
            doc.add_paragraph(f"오류: {cr.error}")
            continue
        for s in res.plan.subtopics:
            sr = cr.subs.get(s.id)
            doc.add_heading(f"{s.ko} — {sr.status if sr else '오류'}", 3)
            if sr and sr.note:
                doc.add_paragraph(sr.note)
            for ch in (sr.chosen if sr else []):
                num = ch.cand.label + ("".join(ch.paragraphs) if ch.paragraphs else "")
                doc.add_paragraph(f"{cr.law_display(ch.cand.act_path)} {num}").runs[0].bold = True
                for wmsg in ch.warnings:
                    doc.add_paragraph(wmsg)
                doc.add_paragraph("번역: " + (ch.translation or ch.translation_note or "번역 없음"))
                doc.add_paragraph("원문: " + ch.cand.text)
    for f in res.footer():
        doc.add_paragraph(f)
    doc.save(path)
    return path


def export(res: ForeignResult, fmt: str, path: Path | None = None):
    if fmt == "docx":
        if path is None:
            raise ValueError("DOCX는 저장 경로가 필요합니다")
        return to_docx(res, path)
    text = {"md": to_markdown, "html": to_html, "csv": to_csv}[fmt](res)
    if path is None:
        return text
    with open(path, "w", encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="") as f:
        f.write(text)
    return path
