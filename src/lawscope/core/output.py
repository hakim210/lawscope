"""출력: 터미널 표, Markdown, CSV, HTML, DOCX (PROMPT §3.4)."""

from __future__ import annotations

import csv
import html
import io
from pathlib import Path
from typing import Any, Sequence

Columns = Sequence[tuple[str, str]]  # (키, 표시 이름)


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "\n".join(_cell(x) for x in v)
    return str(v)


def to_markdown(rows: list[dict], columns: Columns, title: str | None = None, footer: Sequence[str] = ()) -> str:
    out = io.StringIO()
    if title:
        out.write(f"# {title}\n\n")
    out.write("| " + " | ".join(label for _, label in columns) + " |\n")
    out.write("|" + "---|" * len(columns) + "\n")
    for r in rows:
        cells = [_cell(r.get(k)).replace("|", "\\|").replace("\n", "<br>") for k, _ in columns]
        out.write("| " + " | ".join(cells) + " |\n")
    if footer:
        out.write("\n" + "\n".join(f"- {f}" for f in footer) + "\n")
    return out.getvalue()


def to_csv(rows: list[dict], columns: Columns) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([label for _, label in columns])
    for r in rows:
        w.writerow([_cell(r.get(k)) for k, _ in columns])
    return out.getvalue()


def to_html(rows: list[dict], columns: Columns, title: str | None = None, footer: Sequence[str] = ()) -> str:
    head = "".join(f"<th>{html.escape(label)}</th>" for _, label in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(_cell(r.get(k))).replace(chr(10), '<br>')}</td>" for k, _ in columns) + "</tr>"
        for r in rows
    )
    t = html.escape(title or "LawScope")
    foot = "".join(f"<li>{html.escape(f)}</li>" for f in footer)
    return (
        f"<!doctype html><html lang='ko'><meta charset='utf-8'><title>{t}</title>"
        "<style>body{font-family:sans-serif;margin:16px}table{border-collapse:collapse}"
        "td,th{border:1px solid #999;padding:4px 6px;vertical-align:top}th{background:#eee}</style>"
        f"<h1>{t}</h1><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table><ul>{foot}</ul></html>"
    )


def to_docx(rows: list[dict], columns: Columns, path: Path, title: str | None = None, footer: Sequence[str] = ()) -> Path:
    from docx import Document

    doc = Document()
    if title:
        doc.add_heading(title, level=1)
    table = doc.add_table(rows=1, cols=len(columns))
    table.style = "Table Grid"
    for i, (_, label) in enumerate(columns):
        table.rows[0].cells[i].text = label
    for r in rows:
        cells = table.add_row().cells
        for i, (k, _) in enumerate(columns):
            cells[i].text = _cell(r.get(k))
    for f in footer:
        doc.add_paragraph(f)
    doc.save(str(path))
    return path


def render_terminal(rows: list[dict], columns: Columns, title: str | None = None, footer: Sequence[str] = ()) -> None:
    from rich.console import Console
    from rich.table import Table

    table = Table(title=title, show_lines=True)
    for _, label in columns:
        table.add_column(label, overflow="fold")
    for r in rows:
        table.add_row(*[_cell(r.get(k)) for k, _ in columns])
    console = Console()
    console.print(table)
    for f in footer:
        console.print(f"[dim]{f}[/dim]")


def export(rows: list[dict], columns: Columns, fmt: str, path: Path | None = None,
           title: str | None = None, footer: Sequence[str] = ()) -> str | Path | None:
    fmt = fmt.lower()
    if fmt == "terminal":
        render_terminal(rows, columns, title, footer)
        return None
    if fmt == "docx":
        if path is None:
            raise ValueError("DOCX는 저장 경로가 필요합니다")
        return to_docx(rows, columns, path, title, footer)
    text = {"md": lambda: to_markdown(rows, columns, title, footer),
            "csv": lambda: to_csv(rows, columns),
            "html": lambda: to_html(rows, columns, title, footer)}.get(fmt)
    if text is None:
        raise ValueError(f"지원하지 않는 형식: {fmt}")
    content = text()
    if path is None:
        return content
    # CSV는 엑셀에서 한글이 깨지지 않도록 BOM 포함
    # newline="": csv 모듈이 넣은 \r\n이 Windows에서 \r\r\n으로 바뀌지 않게 함
    with open(path, "w", encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="") as f:
        f.write(content)
    return Path(path)
