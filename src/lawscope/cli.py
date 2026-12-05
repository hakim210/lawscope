"""LawScope CLI (Typer).

마일스톤 2: setup, doctor, keys. bills/history는 마일스톤 3·4에서 구현한다.
"""

from __future__ import annotations

import sqlite3
import sys

import typer
from rich.console import Console
from rich.table import Table

from .core.app import make_app
from .core.llm_client import NOTICE_TEXT, PROVIDER_KEY

app = typer.Typer(help="LawScope — 의안·법령 통합 조사 도구", no_args_is_help=True)
console = Console()

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows 콘솔 한글 깨짐 방지
    except Exception:
        pass


@app.command()
def setup(
    store: str = typer.Option("keyring", help="키 저장 위치: keyring(OS 키체인) | env(.env 파일)"),
    check_only: bool = typer.Option(False, "--check", help="입력 없이 점검만"),
):
    """누락된 키를 점검하고, 안내를 보여 주고, 입력받아 저장한다. LLM 전송 고지도 확인한다."""
    a = make_app()
    table = Table(title="인증키 상태")
    for col in ("키", "상태", "출처", "제한되는 기능"):
        table.add_column(col)
    for st in a.keys.status():
        table.add_row(st.spec.label, "있음 " + (st.masked or "") if st.present else "[red]없음[/red]",
                      st.origin or "-", ", ".join(st.spec.affects))
    console.print(table)

    provider = a.config.get("llm.provider")
    for msg in a.keys.missing_messages(PROVIDER_KEY.get(provider)):
        console.print(f"[yellow]- {msg}[/yellow]")
    if check_only:
        return

    for st in a.keys.status():
        if st.present:
            continue
        if st.spec.group == "llm" and st.spec.name != PROVIDER_KEY.get(provider):
            continue
        console.print(f"\n[bold]{st.spec.label}[/bold] 발급: {st.spec.url} (자세한 절차: docs/SETUP_KEYS.md)")
        value = typer.prompt("값을 붙여 넣으세요(건너뛰려면 Enter)", default="", show_default=False, hide_input=True)
        if value.strip():
            where = a.keys.set(st.spec.name, value, backend=store)
            console.print(f"저장했습니다({where}).")

    if not a.llm.notice_acknowledged():
        console.print("\n" + NOTICE_TEXT)
        if typer.confirm("위 내용을 확인했습니까?", default=True):
            a.llm.acknowledge_notice()
            console.print("확인을 기록했습니다.")


@app.command()
def doctor():
    """실행 환경 점검: Python, SQLite FTS5, sqlite-vec, Kiwi, GPU, 키, LLM 예산."""
    a = make_app()
    ok = True
    console.print(f"Python {sys.version.split()[0]} / 데이터 폴더: {a.config.data_dir}")
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        console.print(f"SQLite {sqlite3.sqlite_version}: FTS5 사용 가능")
    except Exception as e:
        ok = False
        console.print(f"[red]FTS5 사용 불가: {e}[/red]")
    try:
        v = a.db.execute("SELECT vec_version()").fetchone()[0]
        console.print(f"sqlite-vec {v}: 사용 가능")
    except Exception as e:
        ok = False
        console.print(f"[red]sqlite-vec 오류: {e}[/red]")
    try:
        from .core.tokenize_ko import tokenize

        tokenize("시험")
        console.print("Kiwi 형태소 분석기: 사용 가능")
    except Exception as e:
        ok = False
        console.print(f"[red]Kiwi 오류: {e}[/red]")
    try:
        import torch

        gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "없음(CPU 사용)"
        console.print(f"PyTorch {torch.__version__}, GPU: {gpu}")
    except ImportError:
        console.print("PyTorch 미설치: 임베딩 인덱싱 불가(질의 인코딩은 ONNX 경로로 별도 지원 예정)")
    present = [s.spec.name for s in a.keys.status() if s.present]
    console.print(f"키: {', '.join(present) if present else '없음'}")
    b = a.llm.budget_status()
    console.print(f"LLM 예산 {b.month}: ${b.spent_usd:.4f} / ${b.budget_usd:.2f}")
    raise typer.Exit(0 if ok else 1)


@app.command()
def bills():
    """(마일스톤 3) 의안 검색."""
    console.print("의안 검색(M1)은 마일스톤 3에서 구현됩니다.")


@app.command()
def history():
    """(마일스톤 4) 법 조항 개정 역사."""
    console.print("개정 이력(M2)은 마일스톤 4에서 구현됩니다.")


if __name__ == "__main__":
    app()
