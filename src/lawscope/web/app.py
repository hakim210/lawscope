"""로컬 웹 화면 (FastAPI + Jinja2, 서버 렌더링). 127.0.0.1에서만 연다.

화면: 의안 검색(M1) / 개정 이력(M2) / 설정(키, LLM 전송 고지, 공급사).
검색·이력 요청은 request_lock으로 하나씩 처리하고, DB 쓰기는 각 기능이 app.db_lock으로 짧게 잠근다(1인용 로컬 앱).
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..core.app import App, make_app
from ..core.keys import KEY_SPECS
from ..core.llm_client import NOTICE_TEXT, PROVIDER_KEY
from .jobs import ForeignJob, SyncJob, check_connections

TEMPLATES = Path(__file__).parent / "templates"
STATUS_CHOICES = ["원안가결", "수정가결", "부결", "폐기", "대안반영폐기", "수정안반영폐기", "임기만료폐기", "철회", "계류"]
KIND_CHOICES = ["의원", "정부", "위원장"]


def _int(v: str | None) -> int | None:
    return int(v) if v not in (None, "") else None


def _download(rows: list[dict], columns, fmt: str, title: str, footer: list[str], stem: str) -> Response:
    from ..core import output

    media = {"md": "text/markdown", "csv": "text/csv", "html": "text/html",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[fmt]
    if fmt == "docx":
        with tempfile.TemporaryDirectory() as d:
            p = output.export(rows, columns, "docx", Path(d) / "out.docx", title=title, footer=footer)
            data = Path(p).read_bytes()
    else:
        text = output.export(rows, columns, fmt, None, title=title, footer=footer)
        data = (("\ufeff" if fmt == "csv" else "") + text).encode("utf-8")
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{stem}.{fmt}"})


def create_app(lawscope_app: App | None = None) -> FastAPI:
    core = lawscope_app or make_app()
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]))
    api = FastAPI(title="LawScope", docs_url=None, redoc_url=None)
    # 검색·이력 요청은 한 번에 하나씩 처리한다. db_lock을 요청 전체에 걸면 안 된다:
    # 요청 안에서 띄운 작업 스레드(조문 수집, LLM 요약)가 db_lock을 기다리다 교착된다.
    request_lock = threading.Lock()
    job = SyncJob()
    fjob = ForeignJob()

    def render(name: str, **ctx) -> HTMLResponse:
        provider = core.config.get("llm.provider")
        ctx.setdefault("notice_needed", not core.llm.notice_acknowledged())
        ctx.setdefault("llm_ready", core.llm.available(provider))
        ctx.setdefault("provider", provider)
        return HTMLResponse(env.get_template(name).render(**ctx))

    def run_search(q, from_term, to_term, from_date, to_date, top, status, kind, summary):
        from ..bills.search import PeriodSpec, search_bills, to_date as _d

        period = PeriodSpec(_int(from_term), _int(to_term), _d(from_date), _d(to_date))
        return search_bills(core, q, period, top_n=int(top or 20), status=status or None,
                            proposer_kind=kind or None, with_summary=bool(summary))

    @api.get("/", response_class=HTMLResponse)
    def index(request: Request, q: str = "", from_term: str = "", to_term: str = "", from_date: str = "",
              to_date: str = "", top: str = "20", status: list[str] = Query(default=[]),
              kind: list[str] = Query(default=[]), summary: str = ""):
        form = dict(q=q, from_term=from_term, to_term=to_term, from_date=from_date, to_date=to_date, top=top,
                    status=status, kind=kind, summary=summary if q else "1")
        result, error = None, None
        if q.strip():
            try:
                with request_lock:
                    result = run_search(q.strip(), from_term, to_term, from_date, to_date, top, status, kind, summary)
            except ValueError as e:
                error = str(e)
            except Exception as e:  # 화면에 원인을 보여 준다
                error = f"{type(e).__name__}: {e}"
        return render("index.html", form=form, result=result, error=error, status_choices=STATUS_CHOICES,
                      kind_choices=KIND_CHOICES, terms=list(range(13, 23)),
                      export_qs=str(request.url.query))

    @api.get("/export")
    def export(fmt: str, q: str, from_term: str = "", to_term: str = "", from_date: str = "", to_date: str = "",
               top: str = "20", status: list[str] = Query(default=[]), kind: list[str] = Query(default=[]),
               summary: str = ""):
        from ..bills.search import COLUMNS

        with request_lock:
            res = run_search(q, from_term, to_term, from_date, to_date, top, status, kind, summary)
        rows = [r.as_display() for r in res.rows]
        return _download(rows, COLUMNS, fmt, f"의안 검색: {q}", res.footer(), "lawscope_bills")

    def run_history(law, article, keyword, around, reverse, pred, explain):
        from ..history.trace import trace

        return trace(core, law, article=article or None, keyword=keyword or None, around=_int(around),
                     reverse=bool(reverse), with_predecessors=bool(pred), explain=bool(explain))

    @api.get("/history", response_class=HTMLResponse)
    def history(request: Request, law: str = "", article: str = "", keyword: str = "", around: str = "",
                reverse: str = "", pred: str = "", explain: str = ""):
        from ..history.diff import render_html
        from ..history.trace import HistoryError

        form = dict(law=law, article=article, keyword=keyword, around=around, reverse=reverse,
                    pred=pred if law else "1", explain=explain)
        result, error, events = None, None, []
        if law.strip():
            try:
                with request_lock:
                    result = run_history(law.strip(), article.strip(), keyword.strip(), around, reverse, pred, explain)
                events = result.keyword_events()
            except HistoryError as e:
                error = str(e)
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
        env.globals["diff_html"] = render_html
        return render("history.html", form=form, result=result, error=error, events=events,
                      export_qs=str(request.url.query))

    @api.get("/history/export")
    def history_export(fmt: str, law: str, article: str = "", keyword: str = "", around: str = "",
                       reverse: str = "", pred: str = "", explain: str = ""):
        from ..core import output
        from ..history.trace import COLUMNS

        with request_lock:
            res = run_history(law, article, keyword, around, reverse, pred, explain)
        rows = res.rows()
        title = f"개정 이력: {res.query_desc}"
        footer = res.header() + [f"키워드 등장 횟수 변화: {x}" for x in res.keyword_events()] + res.footer()
        return _download(rows, COLUMNS, fmt, title, footer, "lawscope_history")

    @api.get("/settings", response_class=HTMLResponse)
    def settings(msg: str = "", check: str = ""):
        from ..bills.sync import current_age

        with core.db_lock:
            statuses = core.keys.status()
            budget = core.llm.budget_status()
            age = current_age()
            last = core.db.execute("SELECT MAX(updated_at), COUNT(*) FROM bills WHERE age=?", (age,)).fetchone()
        checks = check_connections(core) if check else None
        return render("settings.html", statuses=statuses, notice=NOTICE_TEXT, budget=budget, msg=msg,
                      providers=list(PROVIDER_KEY), specs=KEY_SPECS, checks=checks, job=job, age=age,
                      last_update=last[0], age_bills=last[1])

    @api.get("/foreign", response_class=HTMLResponse)
    def foreign_page(q: str = "", countries: list[str] = Query(default=[]), tier1: str = ""):
        from ..foreign.countries import COUNTRIES, DEFAULT, TIER1
        from ..foreign.decompose import decompose

        sel = countries or list(DEFAULT)
        form = dict(q=q, countries=sel, tier1=tier1 if q else "1")
        plan, error = None, None
        if q.strip():
            try:
                with request_lock:
                    plan = decompose(core, q.strip(), sel + [c for c in TIER1 if c not in sel])
            except Exception as e:
                error = f"질의 분해 실패: {e}"
        return render("foreign.html", form=form, plan=plan, error=error, all_countries=COUNTRIES,
                      tier1_codes=TIER1, job=fjob, step="plan" if plan else "query")

    @api.post("/foreign/run")
    async def foreign_run(request: Request):
        from ..foreign.countries import COUNTRIES, TIER1
        from ..foreign.decompose import Plan, decompose

        f = await request.form()
        plan = Plan.from_json(f["plan"])
        countries = [c for c in f.getlist("countries") if c in COUNTRIES]
        new_subs = [x.strip() for x in str(f.get("subtopics", "")).splitlines() if x.strip()]
        if new_subs and new_subs != [s.ko for s in plan.subtopics]:
            # 하위 항목을 고쳤으면 그 항목으로 나라별 검색어를 다시 만든다
            with request_lock:
                plan = decompose(core, plan.query, countries + [c for c in TIER1 if c not in countries], new_subs)
            return render("foreign.html", form=dict(q=plan.query, countries=countries, tier1=f.get("tier1", "")),
                          plan=plan, error=None, all_countries=COUNTRIES, tier1_codes=TIER1, job=fjob, step="plan",
                          msg="하위 항목을 바꿔 검색어를 다시 만들었습니다. 확인 후 검색하세요.")
        for code, cp in plan.countries.items():
            for s in plan.subtopics:
                v = f.get(f"q_{code}_{s.id}")
                if v is not None:
                    cp.queries[s.id] = [x.strip() for x in str(v).split(",") if x.strip()][:3]
        plan.source = "사용자 확인"
        if not fjob.start(core, plan, countries, bool(f.get("tier1"))):
            return RedirectResponse("/foreign/result?msg=이미 진행 중입니다", status_code=303)
        return RedirectResponse("/foreign/result", status_code=303)

    @api.get("/foreign/result", response_class=HTMLResponse)
    def foreign_result(msg: str = ""):
        from ..foreign.report import to_markdown  # noqa: F401  (내보내기와 같은 내용)

        return render("foreign_result.html", job=fjob, res=fjob.result, msg=msg)

    @api.get("/foreign/export")
    def foreign_export(fmt: str):
        from ..foreign.report import export

        if fjob.result is None:
            return RedirectResponse("/foreign", status_code=303)
        media = {"md": "text/markdown", "csv": "text/csv", "html": "text/html",
                 "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[fmt]
        if fmt == "docx":
            with tempfile.TemporaryDirectory() as d:
                data = Path(export(fjob.result, "docx", Path(d) / "out.docx")).read_bytes()
        else:
            data = (("﻿" if fmt == "csv" else "") + export(fjob.result, fmt)).encode("utf-8")
        return Response(data, media_type=media,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''lawscope_foreign.{fmt}"})

    HELP_DOCS = {"guide": ("사용 안내", "사용안내.md"), "keys": ("인증키 발급 안내", "SETUP_KEYS.md"),
                 "security": ("보안 정책", "SECURITY.md")}

    @api.get("/help", response_class=HTMLResponse)
    def help_page(doc: str = "guide"):
        from markdown_it import MarkdownIt

        title, fname = HELP_DOCS.get(doc, HELP_DOCS["guide"])
        path = core.config.home / "docs" / fname
        body = (MarkdownIt("commonmark").enable("table").render(path.read_text(encoding="utf-8"))
                if path.exists() else f"<p>{fname} 파일이 없습니다.</p>")
        return render("help.html", title=title, body=body, docs=HELP_DOCS, current=doc)

    @api.post("/sync/start")
    def sync_start():
        from ..bills.sync import current_age

        started = job.start(core, [current_age()])
        return RedirectResponse("/sync" if started else "/sync?msg=이미 진행 중입니다", status_code=303)

    @api.get("/sync", response_class=HTMLResponse)
    def sync_page(msg: str = ""):
        return render("sync.html", job=job, msg=msg)

    @api.post("/settings/key")
    def save_key(name: str = Form(...), value: str = Form(...)):
        if name not in {s.name for s in KEY_SPECS} or not value.strip():
            return RedirectResponse("/settings?msg=입력값을 확인하세요", status_code=303)
        try:
            where = core.keys.set(name, value, backend="keyring")
        except Exception as e:  # 보안 정책으로 OS 키체인을 못 쓰는 PC
            where = core.keys.set(name, value, backend="env")
            where += f" — OS 키체인을 쓸 수 없어({type(e).__name__}) 이 폴더의 .env 파일에 저장했습니다"
        core.__dict__.pop("assembly", None)  # 새 키로 수집기 다시 만들기
        core.__dict__.pop("moleg", None)
        core.llm._adapters.clear()
        return RedirectResponse(f"/settings?msg={name} 저장({where})", status_code=303)

    @api.post("/settings/ack")
    def ack():
        with core.db_lock:
            core.llm.acknowledge_notice()
        return RedirectResponse("/settings?msg=LLM 전송 고지 확인을 기록했습니다", status_code=303)

    @api.post("/settings/provider")
    def set_provider(provider: str = Form(...)):
        if provider not in PROVIDER_KEY:
            return RedirectResponse("/settings?msg=알 수 없는 공급사", status_code=303)
        toml = core.config.home / "lawscope.toml"
        lines = toml.read_text(encoding="utf-8").splitlines() if toml.exists() else []
        out, in_llm, done = [], False, False
        for ln in lines:
            s = ln.strip()
            if s.startswith("["):
                if in_llm and not done:
                    out.append(f'provider = "{provider}"')
                    done = True
                in_llm = s == "[llm]"
            if in_llm and s.startswith("provider"):
                out.append(f'provider = "{provider}"')
                done = True
                continue
            out.append(ln)
        if not done:
            if not in_llm:
                out.append("[llm]")
            out.append(f'provider = "{provider}"')
        toml.write_text("\n".join(out) + "\n", encoding="utf-8")
        core.config.values["llm"]["provider"] = provider
        return RedirectResponse(f"/settings?msg=LLM 공급사를 {provider}(으)로 바꿨습니다", status_code=303)

    return api
