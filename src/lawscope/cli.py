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


bills_app = typer.Typer(help="M1 의안 수집·검색", no_args_is_help=True)
app.add_typer(bills_app, name="bills")


class _progress_bars:
    """tqdm처럼 진행 막대를 보여 준다. 터미널이 아니면(파일로 출력) 10% 단위로 한 줄씩 기록."""

    def __init__(self):
        from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskProgressColumn, TextColumn, \
            TimeElapsedColumn, TimeRemainingColumn

        self.tty = console.is_terminal
        self.tasks: dict[str, int] = {}
        self.last_pct: dict[str, int] = {}
        self.prog = Progress(TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(), MofNCompleteColumn(),
                             TextColumn("경과"), TimeElapsedColumn(), TextColumn("남음"), TimeRemainingColumn(),
                             console=console) if self.tty else None

    def __enter__(self):
        if self.prog:
            self.prog.start()
        return self

    def __exit__(self, *exc):
        if self.prog:
            self.prog.stop()

    def __call__(self, name: str, done: int, total: int) -> None:
        if self.prog:
            if name not in self.tasks:
                self.tasks[name] = self.prog.add_task(name, total=total or 1)
            self.prog.update(self.tasks[name], completed=done, total=total or 1)
            return
        pct = int(100 * done / total) if total else 100
        if pct // 10 != self.last_pct.get(name, -1) // 10 or done == total:
            self.last_pct[name] = pct
            console.print(f"  {name}: {done}/{total} ({pct}%)")


@bills_app.command("status")
def bills_status(watch: bool = typer.Option(False, "--watch", help="5초마다 새로 고침(끝내려면 Ctrl+C)")):
    """수집·색인 진행률(DB 기준). 수집이 돌고 있는 중에도 확인할 수 있다."""
    import time

    from rich.live import Live
    from rich.progress_bar import ProgressBar

    from .bills.sync import sync_status
    from .core.store import open_db

    a = make_app()
    expected: dict[int, int] = {}

    def expected_total(age: int, have: int) -> int:
        """아직 목록을 받지 않은 대수는 API의 전체 건수(list_total_count)로 분모를 채운다."""
        if have:
            return have
        if age not in expected:
            try:
                expected[age] = a.assembly.total("TVBPMBILL11", {"AGE": str(age)}, max_age_s=86400)
            except Exception:
                expected[age] = 0
        return expected[age]

    def table():
        conn = open_db(a.config.db_path)  # 읽기 전용으로 짧게 연다
        try:
            rows = sync_status(conn)
        finally:
            conn.close()
        for r in rows:
            r.bills_expected = expected_total(r.age, r.bills)
        t = Table(title=f"의안 수집·색인 진행률 ({time.strftime('%H:%M:%S')})")
        for col in ("대수", "법률안", "제안이유 조회", "", "색인", ""):
            t.add_column(col)
        tb = tsd = tix = ttx = 0
        for r in rows:
            n = r.bills_expected
            tb, tsd, tix, ttx = tb + n, tsd + r.summaries_done, tix + r.indexed, ttx + r.summaries_text
            t.add_row(f"제{r.age}대", f"{n:,}" + ("" if r.bills else " (목록 대기)"),
                      ProgressBar(total=max(n, 1), completed=r.summaries_done, width=24),
                      f"{r.summaries_done:,}/{n:,} ({100 * r.summaries_done / n if n else 0:.0f}%)",
                      ProgressBar(total=max(r.summaries_text, 1), completed=r.indexed, width=24),
                      f"{r.indexed:,}/{r.summaries_text:,}")
        t.add_row("합계", f"{tb:,}", ProgressBar(total=max(tb, 1), completed=tsd, width=24),
                  f"{tsd:,}/{tb:,} ({100 * tsd / tb if tb else 0:.0f}%)",
                  ProgressBar(total=max(ttx, 1), completed=tix, width=24), f"{tix:,}/{ttx:,}")
        return t

    if not watch:
        console.print(table())
        console.print("[dim]'목록 대기'는 아직 받지 않은 대수로, 건수는 API의 전체 건수입니다. 색인 열의 분모는 원문이 있는 의안 수입니다.[/dim]")
        return
    with Live(table(), console=console, refresh_per_second=1) as live:
        try:
            while True:
                time.sleep(5)
                live.update(table())
        except KeyboardInterrupt:
            pass


@bills_app.command("sync")
def bills_sync(
    term: str = typer.Option("13-22", help="수집할 대수 범위, 예: 13-22, 21"),
    no_index: bool = typer.Option(False, "--no-index", help="색인은 건너뛰기"),
    reindex: bool = typer.Option(False, "--reindex", help="해당 대수를 모두 다시 색인"),
):
    """국회 API에서 법률안·제안이유를 수집하고 색인한다(증분: 이미 받은 것은 건너뜀)."""
    from .bills.search import parse_term_range
    from .bills.sync import sync_bills

    lo, hi = parse_term_range(term)
    a = make_app()
    with _progress_bars() as prog:
        r = sync_bills(a, list(range(lo, hi + 1)), index=not no_index, reindex=reindex,
                       log=lambda m: console.print(m), progress=prog)
    console.print(f"완료: 법률안 {r.bills}건, 제안이유 신규 {r.summaries_fetched}건(없음 {r.summaries_missing}), "
                  f"대안 연결 {r.alt_links}건, 색인 {r.indexed_docs}건, {r.seconds:.0f}초")
    if r.stopped_reason:
        console.print(f"[yellow]{r.stopped_reason}[/yellow]")


@bills_app.command("search")
def bills_search(
    query: str = typer.Argument(..., help="찾을 내용(예: 여성 비례대표후보 순번)"),
    from_term: int = typer.Option(None, "--from-term", help="시작 대수"),
    to_term: int = typer.Option(None, "--to-term", help="끝 대수"),
    from_date: str = typer.Option(None, "--from-date", help="제안일 시작(YYYY-MM-DD)"),
    to_date: str = typer.Option(None, "--to-date", help="제안일 끝(YYYY-MM-DD)"),
    top: int = typer.Option(20, "--top", help="상위 N건"),
    status: list[str] = typer.Option(None, "--status", help="처리상태(원안가결, 수정가결, 대안반영폐기, 임기만료폐기, 계류 …), 여러 번 지정 가능"),
    proposer: list[str] = typer.Option(None, "--proposer", help="발의자 유형: 위원장 | 정부 | 의원"),
    fmt: str = typer.Option("terminal", "--format", help="terminal | md | csv | html | docx"),
    out: str = typer.Option(None, "--out", help="저장 파일 경로"),
    no_summary: bool = typer.Option(False, "--no-summary", help="LLM 요약 생략"),
):
    """주제·내용으로 의안을 검색해 표로 보여 준다. 대수와 날짜를 함께 주면 교집합."""
    from pathlib import Path

    from .bills.search import COLUMNS, PeriodSpec, search_bills, to_date as _d
    from .core import output

    a = make_app()
    period = PeriodSpec(from_term, to_term, _d(from_date), _d(to_date))
    res = search_bills(a, query, period, top_n=top, status=status or None, proposer_kind=proposer or None,
                       with_summary=not no_summary)
    rows = [r.as_display() for r in res.rows]
    path = Path(out) if out else None
    if fmt == "terminal" and path is None:
        output.export(rows, COLUMNS, "terminal", title=f"의안 검색: {query}", footer=res.footer())
    else:
        written = output.export(rows, COLUMNS, fmt if fmt != "terminal" else "md", path, title=f"의안 검색: {query}",
                                footer=res.footer())
        console.print(f"저장: {written}" if path else written)


index_app = typer.Typer(help="검색 색인 관리", no_args_is_help=True)
app.add_typer(index_app, name="index")


@index_app.command("convert")
def index_convert(to: str = typer.Option("int8", "--to", help="저장 형식 (int8만 지원)"),
                  vacuum: bool = typer.Option(True, "--vacuum/--no-vacuum", help="변환 후 DB 파일 크기 줄이기")):
    """저장된 벡터 형식을 바꾼다(다시 계산하지 않음). float32 → int8이면 벡터 용량이 약 1/4로 준다."""
    import time

    a = make_app()
    db_path = a.config.db_path
    before = db_path.stat().st_size
    idx = a.search_index()
    if idx.vec_storage == to:
        console.print(f"이미 {to} 형식입니다.")
        return
    t = time.time()
    with _progress_bars() as prog:
        n = idx.convert_vec_storage(to, progress=lambda d, tot: prog("벡터 변환", d, tot))
    console.print(f"벡터 {n:,}개를 {to}로 바꿨습니다 ({time.time() - t:.0f}초).")
    if vacuum:
        console.print("DB 파일 정리(VACUUM) 중… 몇 분 걸릴 수 있습니다.")
        a.db.execute("VACUUM")
    console.print(f"DB 크기: {before / 1e9:.2f}GB → {db_path.stat().st_size / 1e9:.2f}GB")


eval_app = typer.Typer(help="평가", no_args_is_help=True)
app.add_typer(eval_app, name="eval")


@eval_app.command("run")
def eval_run(
    answers: str = typer.Option("eval/answers", help="정답 파일 폴더"),
    no_summary: bool = typer.Option(False, "--no-summary", help="LLM 요약 없이 측정"),
):
    """정답 파일(eval/README.md 형식)과 도구 결과를 비교해 표로 출력한다."""
    from pathlib import Path

    from .core import output
    from .evaluation import run_eval, write_report

    a = make_app()
    adir = Path(answers)
    if not (adir / "topics.csv").exists():
        console.print(f"[yellow]{adir / 'topics.csv'}가 없습니다. eval/templates/의 양식을 복사해 채워 주세요(eval/README.md).[/yellow]")
        raise typer.Exit(1)
    results = run_eval(a, adir, with_summary=not no_summary)
    rows = [{"t": r.topic_id, "m": r.module, "q": r.query, "x": ", ".join(f"{k} {v}" for k, v in r.measured.items()),
             "s": f"{r.seconds:.1f}", "v": r.verdict, "n": r.note} for r in results]
    output.export(rows, [("t", "주제"), ("m", "모듈"), ("q", "질의"), ("x", "측정"), ("s", "소요(초)"), ("v", "판정"),
                         ("n", "비고")], "terminal", title="평가 결과")
    console.print(f"저장: {write_report(results, a.config.home / 'eval' / 'results')}")


@app.command()
def web(port: int = typer.Option(8765, help="포트"), no_browser: bool = typer.Option(False, "--no-browser")):
    """웹 화면을 연다(이 PC에서만 접속: 127.0.0.1)."""
    import threading
    import webbrowser

    import uvicorn

    from .web.app import create_app

    import socket

    url = f"http://127.0.0.1:{port}/"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        busy = s.connect_ex(("127.0.0.1", port)) == 0
    if busy:  # 이미 실행 중(두 번 더블클릭 등) → 브라우저만 연다
        console.print(f"LawScope가 이미 실행 중입니다: {url}")
        if not no_browser:
            webbrowser.open(url)
        return
    if not no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    console.print(f"LawScope 웹 화면: {url}  (끝내려면 Ctrl+C)")
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


history_app = typer.Typer(help="M2 법 조항 개정 이력", no_args_is_help=True)
app.add_typer(history_app, name="history")

TERMINAL_HISTORY_COLS = [("prom_date", "공포일"), ("prom_no", "공포번호"), ("rev_kind", "제개정"), ("law_name", "법령명"),
                         ("bills", "가결 의안"), ("changed", "변경 조문"), ("replacements", "바뀐 표현")]


@history_app.command("trace")
def history_trace(
    law: str = typer.Argument(..., help="법령명(예: 공직선거법)"),
    article: str = typer.Option(None, "--article", "-a", help="조 번호(예: 제9조, 제10조의2)"),
    keyword: str = typer.Option(None, "--keyword", "-k", help="키워드(쉼표로 여러 개, 예: 투표구선거관리위원회)"),
    around: int = typer.Option(None, "--around", help="대략의 시점(연도, 예: 2020)"),
    reverse: bool = typer.Option(False, "--reverse", help="역추적: 최신 회차부터 표시"),
    no_predecessors: bool = typer.Option(False, "--no-predecessors", help="선행법(예: 국회의원선거법) 제외"),
    explain: bool = typer.Option(False, "--explain", help="회차별 변경 내용 설명(LLM) 추가"),
    fmt: str = typer.Option("terminal", "--format", help="terminal | md | csv | html | docx"),
    out: str = typer.Option(None, "--out", help="저장 파일 경로"),
):
    """법령의 개정 회차를 시간순으로 보여 준다. 조항·키워드를 주면 바뀐 회차와 신구 대비, 가결 의안을 찾는다."""
    from pathlib import Path

    from .core import output
    from .history.trace import COLUMNS, HistoryError, trace

    a = make_app()
    try:
        with _progress_bars() as prog:
            res = trace(a, law, article=article, keyword=keyword, around=around, reverse=reverse,
                        with_predecessors=not no_predecessors, explain=explain, progress=prog)
    except HistoryError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    title = f"개정 이력: {res.query_desc}"
    head = res.header()
    events = res.keyword_events()
    footer = head + ([f"키워드 등장 횟수 변화: {x}" for x in events]) + res.footer()
    path = Path(out) if out else None
    if fmt == "terminal" and path is None:
        for h in head:
            console.print(f"[yellow]{h}[/yellow]")
        if events:
            console.print("[bold]키워드 등장 횟수가 크게 바뀐 회차[/bold]")
            for x in events:
                console.print(f"  {x}")
        output.export(res.rows(), TERMINAL_HISTORY_COLS, "terminal", title=title, footer=res.footer())
        console.print("[dim]신구 조문 대비·설명 전체는 --format md|html|docx --out 파일로 저장해 보세요.[/dim]")
    else:
        written = output.export(res.rows(), COLUMNS, fmt if fmt != "terminal" else "md", path, title=title, footer=footer)
        console.print(f"저장: {written}" if path else written)


foreign_app = typer.Typer(help="M3 해외 법령 검색 (Lexifina global-law)", no_args_is_help=True)
app.add_typer(foreign_app, name="foreign")


@foreign_app.command("search")
def foreign_search(
    query: str = typer.Argument(..., help="찾을 내용(예: 선거관리기관의 장에 대한 규정: 자격, 선출 방식, 임기, 권한)"),
    countries: str = typer.Option("us,uk,de,fr,jp", "--countries", help="국가 코드(쉼표): us uk de fr jp eu ca au nz"),
    subtopics: str = typer.Option(None, "--subtopics", help="하위 항목을 직접 지정(세미콜론으로 구분)"),
    plan_only: bool = typer.Option(False, "--plan-only", help="질의 분해 결과만 보기"),
    no_tier1: bool = typer.Option(False, "--no-tier1", help="EU·캐나다·호주·뉴질랜드 유사 사례 확인 생략"),
    no_translate: bool = typer.Option(False, "--no-translate", help="번역 생략"),
    fmt: str = typer.Option("terminal", "--format", help="terminal | md | html | csv | docx"),
    out: str = typer.Option(None, "--out", help="저장 파일 경로"),
):
    """해외 법령에서 하위 항목별 조문을 찾아 번역과 원문을 함께 보여 준다. 마지막에 국가 × 하위 항목 요약 표."""
    from pathlib import Path

    from .core import output
    from .foreign.countries import COUNTRIES, TIER1
    from .foreign.decompose import DecomposeError, decompose
    from .foreign.report import export
    from .foreign.search import run

    a = make_app()
    codes = [c.strip() for c in countries.split(",") if c.strip()]
    bad = [c for c in codes if c not in COUNTRIES]
    if bad:
        console.print(f"[red]알 수 없는 국가 코드: {', '.join(bad)}[/red]")
        raise typer.Exit(1)
    subs = [x.strip() for x in subtopics.split(";") if x.strip()] if subtopics else None
    try:
        plan = decompose(a, query, codes + [c for c in TIER1 if c not in codes], subs)
    except DecomposeError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    except Exception as e:  # LLM 키·고지 등
        console.print(f"[red]질의 분해 실패: {e}[/red]")
        raise typer.Exit(1)
    console.print("하위 항목: " + " / ".join(f"{s.id} {s.ko}" for s in plan.subtopics))
    for c in codes:
        cp = plan.countries.get(c)
        if cp:
            console.print(f"  [dim]{COUNTRIES[c].name_ko}: " + "; ".join(f"{sid}={', '.join(q)}" for sid, q in cp.queries.items())
                          + (f" · 법률 후보: {', '.join(l['name'] for l in cp.laws)}" if cp.laws else "") + "[/dim]")
    if plan_only:
        return
    with _progress_bars() as prog:
        res = run(a, plan, countries=codes, check_tier1=not no_tier1, translate_results=not no_translate, progress=prog)
    path = Path(out) if out else None
    if fmt == "terminal" and path is None:
        output.export(res.summary_rows(), [("country", "국가")] + res.summary_columns()[1:], "terminal",
                      title=f"해외 법령 검색: {query}", footer=res.footer())
        console.print("[dim]번역·원문 전체는 --format md|html|docx --out 파일로 저장해 보세요.[/dim]")
    else:
        written = export(res, fmt if fmt != "terminal" else "md", path)
        console.print(f"저장: {written}" if path else written)


if __name__ == "__main__":
    app()
