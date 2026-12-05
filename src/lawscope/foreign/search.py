"""M3 해외 법령 검색 파이프라인 (PROMPT §6, PLAN_M3 v0.2).

나라별로(병렬):
  1) 후보 법령: LLM이 제안한 법률을 global-law에서 확인(find_provision/인용 경로) + 나라 말 검색어로 search_law
  2) 후보 조문: 검색에 걸린 조문 + 확인된 법령·작은 법령의 전체 조문 (나라당 상한)
  3) 순위: 그 나라 말 검색어로 임베딩 유사도(나라별로 따로) + 검색 적중 가산점
  4) 선택: 하위 항목마다 상위 조문을 LLM에 보여 관련 조문만 고름(용도 select). LLM이 없으면 상위 조문을 '후보'로 표시
  5) 번역: 고른 조문만 한국어로(용도 translate, 캐시) → 숫자·번호 검사
1순위 국가는 3)까지만 먼저 돌려 '유사 사례' 기준(하위 항목 절반 이상에서 유사도 ≥ 0.6)을 넘으면 4)~5)까지 처리한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from ..collectors.foreign import us_constitution
from ..collectors.foreign.globallaw import PROVIDER_LABEL, GlobalLawClient, GlobalLawError, Provision
from ..core.llm_client import BudgetExceeded, LLMError, LLMUnavailable, NoticeNotAcknowledged, sdk_error_note
from ..core.timing import timed
from .countries import COUNTRIES, DEFAULT, TIER1, TIER2_NAMES, Country, number_label
from .decompose import Plan
from .verify import check as check_numbers

SIMILAR_MIN = 0.6
TOP_K = 6
MAX_CANDIDATES = 90
FULL_ACT_MAX = 400  # 이 이하 조문 수의 확인된 법령은 전체 조문을 후보로
TEXT_FOR_EMBED = 1800
TEXT_FOR_SELECT = 1400
_DEF_HEAD = re.compile(r"definition|interpretation|begriffsbestimmung|définition|定義|meaning of", re.I)
DEF_FORMS = {"en": "{a} means", "de": "{a} im Sinne", "fr": "{a} désigne", "ja": "{a}とは"}
TRANSLATE_MAX = 6000  # 이보다 긴 조문은 앞부분만 번역(표시)
SLOW_PREFIXES = {"france/national/acts/codes"}


@dataclass
class Candidate:
    path: str
    act_path: str
    heading: str
    label: str
    label_from_data: bool
    text: str = ""
    last_change: str | None = None
    hit_subtopics: set[str] = field(default_factory=set)
    scores: dict[str, float] = field(default_factory=dict)
    truncated: bool = False


@dataclass
class Chosen:
    cand: Candidate
    paragraphs: list[str] = field(default_factory=list)
    translation: str | None = None
    translation_note: str | None = None
    warnings: list[str] = field(default_factory=list)


STATUS_LABEL = {"있음": "해당 조문 있음", "없음": "없음", "오류": "오류", "후보": "후보(확정 아님)"}


@dataclass
class SubResult:
    status: str  # 있음 | 없음 | 오류 | 후보
    chosen: list[Chosen] = field(default_factory=list)
    note: str = ""

    @property
    def label(self) -> str:
        return STATUS_LABEL.get(self.status, self.status)

    def cell(self) -> str:
        if self.status in ("있음", "후보") and self.chosen:
            labels = ", ".join(c.cand.label + ("".join(c.paragraphs) if c.paragraphs else "") for c in self.chosen)
            return labels + (" (후보)" if self.status == "후보" else "")
        return self.status


@dataclass
class CountryResult:
    code: str
    status: str = "정상"  # 정상 | 오류
    error: str | None = None
    acts: dict[str, str] = field(default_factory=dict)  # act_path → 원어 제목
    act_titles_ko: dict[str, str] = field(default_factory=dict)
    subs: dict[str, SubResult] = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)  # 찾아본 법령(없음 판정 근거)
    rejected_laws: list[str] = field(default_factory=list)  # LLM이 제안했지만 확인 안 된 법률
    best_scores: dict[str, float] = field(default_factory=dict)
    seconds: float = 0.0

    @property
    def country(self) -> Country:
        return COUNTRIES[self.code]

    def law_display(self, act_path: str) -> str:
        orig = self.acts.get(act_path) or act_path.rsplit("/", 1)[-1]
        ko = self.act_titles_ko.get(act_path)
        return f"{ko} ({orig})" if ko else orig


@dataclass
class ForeignResult:
    plan: Plan
    countries: dict[str, CountryResult] = field(default_factory=dict)
    tier1_checked: dict[str, tuple[bool, int, str]] = field(default_factory=dict)  # code → (포함?, 기준 넘은 항목 수, 사유)
    warnings: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    calls: int = 0

    def summary_rows(self) -> list[dict]:
        rows = []
        for code, cr in self.countries.items():
            row = {"country": f"{cr.country.name_ko}", "level": cr.country.level}
            for s in self.plan.subtopics:
                row[s.id] = ("오류" if cr.status == "오류" else cr.subs.get(s.id, SubResult("오류")).cell())
            rows.append(row)
        return rows

    def summary_columns(self) -> list[tuple[str, str]]:
        return [("country", "국가")] + [(s.id, s.ko) for s in self.plan.subtopics]

    def footer(self) -> list[str]:
        out = [f"질의: {self.plan.query} / 국가 {len(self.countries)}개 / 소요 {self.elapsed_s:.0f}초 / global-law 호출 {self.calls}회"]
        out.append(f"출처: {PROVIDER_LABEL}의 각국 법령 사본(공식 출처에서 만든 것), 미국 연방헌법은 미국 국립문서보관소 전문. "
                   "법적 효력은 각국 공식 공포본에만 있습니다. 번역은 LLM이 만든 참고 번역입니다.")
        others = [c for c in TIER1 if c not in self.countries]
        if others:
            out.append("추가 가능 국가(1순위, 유사 사례 기준 미달): " + ", ".join(
                f"{COUNTRIES[c].name_ko}({self.tier1_checked[c][2]})" if c in self.tier1_checked else COUNTRIES[c].name_ko
                for c in others))
        out.append("2순위(EU 회원국, 요청 시): " + ", ".join(TIER2_NAMES))
        return out


# ---------------------------------------------------------------------------
def act_of(path: str) -> str:
    parts = path.split("/")
    if path.startswith("us-constitution"):
        return "us-constitution"
    if path.startswith("united-kingdom/uk/legislation/") and len(parts) > 6:
        return "/".join(parts[:6])
    if path.startswith("japan/national/acts/act/") and len(parts) > 6:
        return "/".join(parts[:6])
    return path.rsplit("/", 1)[0]


def _uk_citation_path(citation: str) -> str | None:
    m = re.search(r"(\d{4})\s*c\.?\s*(\d+)", citation or "")
    return f"united-kingdom/uk/legislation/ukpga/{m.group(1)}/{m.group(2)}" if m else None


def _us_citation_path(citation: str) -> str | None:
    m = re.search(r"(\d+)\s*U\.?S\.?C\.?\s*(?:§\s*)?(\d+[\w-]*)?", citation or "")
    if not m:
        return None
    return f"united-states/federal/usc/title-{m.group(1)}" + (f"/{m.group(2)}.md" if m.group(2) else "")


def _complete(app, purpose: str, system: str, user: str, **kw):
    """LLM 호출. 공급사 요청 한도(429) 오류면 20초·40초 기다렸다 두 번까지 다시 시도한다."""
    for attempt in range(3):
        try:
            return app.llm.complete(purpose, system, user, **kw)
        except Exception as e:
            msg = str(e)
            if attempt < 2 and ("429" in msg or "RESOURCE_EXHAUSTED" in msg or "rate" in msg.lower()):
                time.sleep(20 * (attempt + 1))
                continue
            raise


def _q1(app, sql: str, args: tuple):
    """DB 연결 하나를 여러 스레드가 쓰므로 읽기도 db_lock 안에서."""
    with app.db_lock:
        return app.db.execute(sql, args).fetchone()


class _LockedEncoder:
    """나라별 스레드가 임베딩 모델 하나를 같이 쓰므로 한 번에 하나씩 부른다."""

    def __init__(self, enc):
        self._enc, self._lock = enc, threading.Lock()

    def encode_docs(self, texts):
        with self._lock:
            return self._enc.encode_docs(texts)

    def encode_queries(self, texts):
        with self._lock:
            return self._enc.encode_queries(texts)


class _Ctx:
    def __init__(self, app, gl: GlobalLawClient, plan: Plan, encoder, progress):
        self.app, self.gl, self.plan, self.progress = app, gl, plan, progress
        self.enc = _LockedEncoder(encoder)


def _search(ctx: _Ctx, cr: CountryResult, q: str, prefix: str, max_results: int = 30):
    """검색 1회. 서버 시간 초과(30초)는 '적중 없음'으로 보고 메모만 남긴다."""
    if cr.country.lang == "ja" and " " in q.strip():
        q = max(q.split(), key=len)  # 일본어 원문에는 띄어쓰기가 없어 여러 낱말이면 구 검색이 실패함
    try:
        res = ctx.gl.search(q, prefix, max_results=max_results)
    except GlobalLawError as e:
        if "longer than" in str(e) or "stopped" in str(e):
            cr.caveats.append(f"검색 시간 초과로 건너뜀: '{q}' ({prefix})")
            return None
        raise
    cr.caveats += res.caveats
    return res


def _act_title_from_parent(ctx: _Ctx, act: str) -> str | None:
    """일본처럼 법령 폴더 이름이 번호인 경우: 상위 폴더 목록의 제목을 읽는다."""
    parent = act.rsplit("/", 1)[0]
    try:
        sc = ctx.gl.call("list_provisions", {"path": parent}).get("structuredContent") or {}
    except GlobalLawError:
        return None
    for f in sc.get("folders") or []:
        if isinstance(f, dict) and f.get("folder") == act:
            return f.get("title")
    return None


def gather(ctx: _Ctx, code: str) -> tuple[CountryResult, list[Candidate]]:
    """1)~3): 후보 법령·조문을 모으고 하위 항목별 점수를 매긴다."""
    country = COUNTRIES[code]
    cp = ctx.plan.countries.get(code)
    cr = CountryResult(code)
    t0 = time.perf_counter()
    cands: dict[str, Candidate] = {}
    confirmed: list[str] = []
    us_const: list[Provision] = []

    def add(path: str, heading: str = "", sid: str | None = None):
        if path.endswith("/index.md"):
            return
        c = cands.get(path)
        if c is None:
            label, ok = number_label(path, heading)
            c = cands[path] = Candidate(path, act_of(path), heading, label, ok)
        elif heading and not c.heading:
            c.heading = heading
            c.label, c.label_from_data = number_label(path, heading)
        if sid:
            c.hit_subtopics.add(sid)

    # 1) LLM 후보 법령 확인 (global-law에 실제로 있는 것만)
    for law in (cp.laws if cp else []):
        name, cit = law.get("name", ""), law.get("citation", "")
        found = None
        if code == "us" and "constitution" in name.lower():
            found = ("us-constitution", us_constitution.TITLE)
        elif code == "uk" and _uk_citation_path(cit):
            p = _uk_citation_path(cit)
            rows, title = ctx.gl.list_folder(p, limit=1)
            if rows:
                found = (p, title or name)
        if not found:
            for pre in country.prefixes:
                hit = ctx.gl.find_act(name, pre) or ctx.gl.find_act_by_citation(f"{name} {cit}", pre)
                if hit:
                    found = (hit.path, hit.title or name)
                    break
        if not found and code == "us" and _us_citation_path(cit):
            p = _us_citation_path(cit)
            if p.endswith(".md"):
                add(p, "")
                found = (act_of(p), None)
        if found:
            if found[0] not in confirmed:
                confirmed.append(found[0])
            if found[1]:
                cr.acts.setdefault(found[0], found[1])
        else:
            cr.rejected_laws.append(f"{name} {cit}".strip())

    subq = {s.id: (cp.queries.get(s.id, []) if cp else []) or [s.ko] for s in ctx.plan.subtopics}
    anchors = (cp.anchors if cp else []) or []

    # 2) 확인된 법령: 조문 제목으로 미리 고르기 + 그 안에서 검색(빠르고 정확)
    for act in confirmed:
        if act == "us-constitution":
            us_const = us_constitution.fetch(ctx.app.http)
            for p in us_const:
                add(p.path, p.text.split("\n", 1)[0])
            continue
        rows, title = ctx.gl.list_folder(act, limit=1500)
        if title:
            cr.acts.setdefault(act, title)
        if len(rows) <= 60:
            for path, h in rows:
                add(path, h)
        elif rows:
            hv = ctx.enc.encode_docs([h or path.rsplit("/", 1)[-1] for path, h in rows])
            for sid, qs in subq.items():
                qtexts = qs[:3] + [f"{anchors[0]} {q}" for q in qs[:3] if anchors and anchors[0] not in q]
                sims = (hv @ ctx.enc.encode_queries(qtexts).T).max(axis=1)
                for i in np.argsort(-sims)[:20]:
                    add(rows[i][0], rows[i][1], sid)
        for anchor in anchors:  # 핵심어가 나오는 조문은 모든 하위 항목의 후보
            res = _search(ctx, cr, anchor, act, 40)
            for path, _ in (res.lines if res else []):
                add(path, "")
        for sid, qs in subq.items():
            for q in qs[:2]:
                res = _search(ctx, cr, q, act, 20)
                for path, _ in (res.lines if res else []):
                    add(path, "", sid)

    # 3) 넓은 검색: 핵심어로 다른 법령도 찾기(일반 낱말 검색은 무관한 법령을 끌어오므로 쓰지 않음)
    wide_terms = (anchors or [qs[0] for qs in subq.values()][:2])[:4]
    per_term_acts: dict[str, dict[str, int]] = {}
    for term in wide_terms:
        for pre in country.prefixes:
            if confirmed and pre in SLOW_PREFIXES:
                continue  # 법전 전체 검색은 서버 30초 제한에 걸림 → 확인된 법령이 있으면 생략
            res = _search(ctx, cr, term, pre, 20)
            if not res:
                continue
            counts = per_term_acts.setdefault(term, {})
            for path, _ in res.lines:
                add(path, "")
                counts[act_of(path)] = counts.get(act_of(path), 0) + 1
            for a in res.acts:
                counts[a.path] = counts.get(a.path, 0) + max(1, a.matching)
                if a.title:
                    cr.acts.setdefault(a.path, a.title)
                for b in a.best[:2]:
                    add(b, "")
    if ctx.progress:
        ctx.progress(f"{country.name_ko}: 검색", 1, 3)

    # 정의를 묻는 하위 항목: 기본 용어를 그 나라 말의 '정의하는 표현'으로 직접 검색(예: "artificial intelligence means")
    def_sids0 = [s.id for s in ctx.plan.subtopics if any(k in s.ko for k in ("정의", "개념", "뜻"))]
    if def_sids0 and anchors:
        form = DEF_FORMS.get(country.lang, "{a}")
        for a in anchors[:2]:
            for pre in country.prefixes:
                if pre in SLOW_PREFIXES:
                    continue
                res = _search(ctx, cr, form.format(a=a), pre, 20)
                for path, _ in (res.lines if res else []):
                    for sid in def_sids0:
                        add(path, "", sid)
                    per_term_acts.setdefault("def:" + a, {}).setdefault(act_of(path), 0)
                    per_term_acts["def:" + a][act_of(path)] += 1

    # 후보 상한: 확인된 법령 + 넓은 검색에서 적중이 많은 법령 상위 3개
    act_hits: dict[str, int] = {}
    for c in cands.values():
        if c.act_path not in confirmed:
            act_hits[c.act_path] = act_hits.get(c.act_path, 0) + max(1, len(c.hit_subtopics))
    top_other = set(sorted(act_hits, key=lambda a: -act_hits[a])[:2])
    for term, counts in per_term_acts.items():  # 개념(핵심어)마다 상위 2개 → 한 개념이 다른 개념을 밀어내지 않게
        top_other |= set([a for a in sorted(counts, key=lambda a: -counts[a]) if a not in confirmed][:2])
    def_sids = [s.id for s in ctx.plan.subtopics if any(k in s.ko for k in ("정의", "개념", "뜻"))]
    if def_sids:
        for act in [a for a in list(confirmed) + sorted(top_other) if a != "us-constitution"]:
            try:
                rows, _t = ctx.gl.list_folder(act, limit=1500)
            except GlobalLawError:
                continue
            for path, h in rows:
                if _DEF_HEAD.search(h or ""):
                    for sid in def_sids:
                        add(path, h, sid)
    pool = [c for c in cands.values() if c.act_path in confirmed or c.act_path in top_other]
    ordered = sorted(pool, key=lambda c: (c.act_path not in confirmed, -len(c.hit_subtopics)))
    keep = ordered[:MAX_CANDIDATES]

    # 본문 읽기
    gl_paths = [c.path for c in keep if not c.path.startswith("us-constitution")]
    provs, cav = ctx.gl.read(gl_paths) if gl_paths else ([], [])
    cr.caveats = sorted(set(cr.caveats + cav))
    texts: dict[str, Provision] = {p.path: p for p in provs + us_const}
    keep = [c for c in keep if texts.get(c.path) and texts[c.path].text.strip()]
    for c in keep:
        p = texts[c.path]
        c.text, c.last_change, c.truncated = p.text, p.last_change_date, p.truncated
        if not c.label_from_data or not c.heading:
            first = next((ln.strip("#- ").strip() for ln in c.text.splitlines()
                          if ln.strip() and not ln.startswith("## ")), "")
            lab, ok = number_label(c.path, first)
            if ok and (not c.label_from_data or lab != c.label):
                c.label, c.label_from_data = lab, ok
        c.label = c.label.rstrip(".")
    cr.searched = sorted({c.act_path for c in keep})
    for a in cr.searched:
        if a not in cr.acts and a.startswith("japan/"):
            t = _act_title_from_parent(ctx, a)
            if t:
                cr.acts[a] = t
    for a in list(cr.acts):
        if a not in cr.searched:
            cr.acts.pop(a)
    if ctx.progress:
        ctx.progress(f"{country.name_ko}: 본문", 2, 3)

    # 순위: 임베딩(나라별, 그 나라 말 검색어) + 검색 적중 가산점
    if keep:
        dv = ctx.enc.encode_docs([(c.heading + "\n" + c.text)[:TEXT_FOR_EMBED] for c in keep])
        for s in ctx.plan.subtopics:
            # 검색어마다 따로 유사도를 구해 가장 높은 값을 쓴다(여러 검색어를 이어 붙이면 유사도가 낮아짐)
            # 짧은 낱말(예: 任期)만으로는 유사도가 낮다 → 핵심어를 붙인 문장형 질의도 함께 본다(예: 'Chief Electoral Officer term')
            qtexts = subq[s.id][:3] + [f"{anchors[0]} {q}" for q in subq[s.id][:3] if anchors and anchors[0] not in q]
            qv = ctx.enc.encode_queries(qtexts)
            sims = (dv @ qv.T).max(axis=1)
            for c, v in zip(keep, sims):
                c.scores[s.id] = float(v) + (0.03 if s.id in c.hit_subtopics else 0.0)
            cr.best_scores[s.id] = float(max(sims)) if len(sims) else 0.0
    cr.seconds = time.perf_counter() - t0
    return cr, keep


_PARA = re.compile(r"\(\w{1,4}\)|[０-９]{1,3}|[一二三四五六七八九十]{1,3}|[a-z]\)|\d{1,3}\.")  # 맨 아라비아 숫자는 조 번호와 헷갈려 받지 않음
SELECT_SYSTEM = """You select which candidate provisions of one country's legislation answer a sub-question of a research question.
Return ONLY JSON: {"selected": [{"id": "<candidate id>", "paragraphs": ["<paragraph label exactly as printed, e.g. (1) or ２ or (a)>"]}], "none": <true|false>}
Select only provisions that directly regulate the sub-question IN THE CONTEXT OF THE RESEARCH QUESTION (same subject, e.g. the same
institution or activity; a provision about an unrelated body that merely uses similar words does not count). Usually 1-3.
If the sub-question asks for a definition and no narrower definition exists, a statutory definition of the underlying concept counts
(e.g. a definition of "artificial intelligence system" or "deep fake" for "definition of AI-generated content").
If none qualifies, return {"selected": [], "none": true}.
Paragraph labels are optional; give them only when the answer is in specific paragraphs, copied exactly from the text.
Candidate texts may be excerpts ("…" marks omitted parts)."""


def excerpt(text: str, terms: list[str], limit: int = TEXT_FOR_SELECT) -> str:
    """긴 조문: 검색어 낱말이 많이 들어 있는 줄을 원래 순서대로 골라 limit자 안에서 보여 준다(첫 줄은 항상)."""
    if len(text) <= limit:
        return text
    words = {w.lower() for t in terms for w in re.findall(r"\w{2,}", t)}
    lines = [ln for ln in text.splitlines() if ln.strip()]
    scored = sorted(range(1, len(lines)), key=lambda i: -sum(w in lines[i].lower() for w in words))
    keep, size = {0}, len(lines[0])
    for i in scored:
        if size + len(lines[i]) > limit:
            continue
        if not any(w in lines[i].lower() for w in words):
            break
        keep.add(i)
        size += len(lines[i])
    out, prev = [], -1
    for i in sorted(keep):
        if prev >= 0 and i != prev + 1:
            out.append("…")
        out.append(lines[i][:limit])
        prev = i
    return "\n".join(out)


def select(ctx: _Ctx, cr: CountryResult, cands: list[Candidate]) -> None:
    country = cr.country
    cp = ctx.plan.countries.get(cr.code)

    def one(s):
        ranked = sorted(cands, key=lambda c: -c.scores.get(s.id, 0))[:TOP_K]
        if not ranked:
            return s.id, SubResult("없음", note="검색된 조문 없음")
        terms = (cp.queries.get(s.id, []) if cp else []) + (cp.anchors if cp else [])
        listing = "\n\n".join(
            f"[c{i}] {c.label} — {cr.acts.get(c.act_path, c.act_path)}\n{excerpt(c.text, terms)}" for i, c in enumerate(ranked))
        qs = "; ".join(cp.queries.get(s.id, [])) if cp else ""
        user = (f"Research question (Korean): {ctx.plan.query}\nCountry: {country.name_ko} ({country.lang_name})\n"
                f"Sub-question (Korean): {s.ko}\nSearch terms used: {qs}\n\nCandidates:\n{listing}")
        key = hashlib.sha256(f"sel2|{SELECT_SYSTEM}|{user}".encode("utf-8")).hexdigest()
        row = _q1(ctx.app, "SELECT text FROM llm_cache WHERE cache_key=?", (key,))
        try:
            if row:
                text = row[0]
            else:
                r = _complete(ctx.app, "select", SELECT_SYSTEM, user, max_tokens=800, expected_output_tokens=150)
                text = r.text
                with ctx.app.llm_lock:
                    ctx.app.db.execute("INSERT OR REPLACE INTO llm_cache(cache_key, purpose, provider, model, text, created_at) "
                                       "VALUES(?,?,?,?,?,?)", (key, "select", r.provider, r.model, text,
                                                               datetime.now().isoformat(timespec="seconds")))
                    ctx.app.db.commit()
            t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
            d = json.loads(t[t.find("{"): t.rfind("}") + 1])
        except (LLMUnavailable, NoticeNotAcknowledged, BudgetExceeded) as e:
            why = {LLMUnavailable: "LLM 키 없음", NoticeNotAcknowledged: "LLM 전송 고지 미확인",
                   BudgetExceeded: "월 예산 초과"}[type(e)]
            return s.id, SubResult("후보", [Chosen(c) for c in ranked[:2]], note=f"{why} — 유사도 상위 조문을 후보로 표시")
        except (LLMError, ValueError) as e:
            return s.id, SubResult("후보", [Chosen(c) for c in ranked[:2]], note=f"LLM 선택 실패({e}) — 유사도 상위 후보")
        except Exception as e:
            return s.id, SubResult("후보", [Chosen(c) for c in ranked[:2]], note=sdk_error_note("선택", e) + " — 유사도 상위 후보")
        chosen = []
        for x in d.get("selected") or []:
            m = re.fullmatch(r"c(\d+)", str(x.get("id", "")).strip())
            if not m or int(m.group(1)) >= len(ranked):
                continue  # 목록에 없는 번호는 버린다
            c = ranked[int(m.group(1))]
            paras = [p for p in (x.get("paragraphs") or []) if isinstance(p, str) and _PARA.fullmatch(p.strip())
                     and p.strip() in c.text]
            chosen.append(Chosen(c, [p.strip() for p in paras][:4]))
        if not chosen:
            return s.id, SubResult("없음", note="상위 조문 중 해당 규정 없음(LLM 판정). 찾아본 법령: " +
                                   ", ".join(cr.acts.get(a, a.rsplit('/', 1)[-1]) for a in cr.searched[:8]))
        return s.id, SubResult("있음", chosen)

    with ThreadPoolExecutor(max_workers=4) as ex:
        for sid, sr in ex.map(one, ctx.plan.subtopics):
            cr.subs[sid] = sr


TRANSLATE_SYSTEM_BASE = (
    "You translate foreign legislation into Korean for legal research. Translate faithfully and completely; output only the translation.\n"
    "- Keep every number as Arabic digits. Keep provision and paragraph labels (§, Art., s., (1), (a), 第…条 …) exactly as in the original. Keep line breaks.\n"
    "- Names of institutions, offices/positions and statutes: use the name commonly used in Korean government and legal writing, not a word-by-word "
    "rendering (e.g. 'Bundesministerium des Innern und für Heimat' → '연방내무부', 'Electoral Commission' → '선거위원회'), and at its first "
    "occurrence in this text add the original in parentheses right after it, e.g. '연방선거관리관(Bundeswahlleiter)', "
    "'연방내무부(Bundesministerium des Innern und für Heimat)', '1983년 국민대표법(Representation of the People Act 1983)'.\n"
    "- When the text refers to structural units, translate them with this country's Korean convention: {units}"
)
STRUCTURE_UNITS = {
    "uk": "section=조, subsection=항, paragraph=목, sub-paragraph=호, Schedule=별표(Schedule)",
    "us": "section=조, subsection (a)=항, paragraph (1)=호, subparagraph (A)=목, clause (i)=세목, chapter=장, title=편",
    "de": "§=조, Absatz=항, Satz=문, Nummer=호, Buchstabe=목, Artikel=조(기본법)",
    "fr": "article=조, alinéa=항, 1°=호, a)=목, chapitre=장, titre=편, livre=권",
    "jp": "条=조, 項=항, 号=호, イ・ロ・ハ=목, 章=장, 節=절",
    "eu": "Article=조, paragraph=항, point (a)=호, point (i)=목, Chapter=장, Title=편, Annex=부속서",
    "ca": "section=조, subsection=항, paragraph=호, subparagraph=목, Part=편, Schedule=별표(Schedule)",
    "au": "section=조, subsection=항, paragraph=호, subparagraph=목, Part=편, Division=절, Schedule=별표(Schedule)",
    "nz": "section=조, subsection=항, paragraph=호, subparagraph=목, Part=편, Schedule=별표(Schedule)",
}


def translate_system(code: str) -> str:
    return TRANSLATE_SYSTEM_BASE.format(units=STRUCTURE_UNITS.get(code, "use standard Korean statutory terms (조·항·호·목)"))
TITLE_SYSTEM = ("Translate each statute title into Korean as used in Korean legal writing. Return ONLY JSON mapping each "
                "given key to its Korean title.")


def _translate(app, text: str, system: str) -> tuple[str | None, str | None]:
    # 지시문이 바뀌면 다시 번역되도록 지시문도 캐시 키에 넣는다
    sha = hashlib.sha256((hashlib.sha256(system.encode("utf-8")).hexdigest()[:12] + "|" + text).encode("utf-8")).hexdigest()
    row = _q1(app, "SELECT text_out FROM translations WHERE text_sha256=? AND target_lang='ko'", (sha,))
    if row:
        return row[0], None
    try:
        r = _complete(app, "translate", system, text, max_tokens=6000, expected_output_tokens=min(3000, len(text)))
    except LLMUnavailable:
        return None, "LLM 키 없음 — 번역 미확인"
    except NoticeNotAcknowledged:
        return None, "LLM 전송 고지 미확인 — 번역 미확인"
    except BudgetExceeded:
        return None, "월 예산 초과 — 번역 미확인"
    except LLMError as e:
        return None, f"번역 실패: {e}"
    except Exception as e:
        return None, sdk_error_note("번역", e)
    with app.llm_lock:
        app.db.execute("INSERT OR REPLACE INTO translations(text_sha256, target_lang, provider, model, text_out, created_at) "
                       "VALUES(?,?,?,?,?,?)", (sha, "ko", r.provider, r.model, r.text.strip(),
                                               datetime.now().isoformat(timespec="seconds")))
        app.db.commit()
    return r.text.strip(), None


def complete_texts(ctx: _Ctx, cr: CountryResult) -> None:
    """최종 선택된 조문 중 앞부분만 받은 것은 끝까지 다시 읽는다."""
    cut = list({ch.cand.path: ch.cand for sr in cr.subs.values() for ch in sr.chosen if ch.cand.truncated}.values())
    if not cut:
        return
    provs, _ = ctx.gl.read([c.path for c in cut], full=True)
    got = {p.path: p.text for p in provs}
    for c in cut:
        if got.get(c.path):
            c.text, c.truncated = got[c.path], False


def translate(ctx: _Ctx, cr: CountryResult) -> None:
    complete_texts(ctx, cr)
    items = [ch for sr in cr.subs.values() for ch in sr.chosen]
    uniq = {ch.cand.path: ch for ch in items}

    def one(ch: Chosen):
        src = ch.cand.text[:TRANSLATE_MAX]
        tr, note = _translate(ctx.app, src, translate_system(cr.code))
        if tr and len(ch.cand.text) > TRANSLATE_MAX:
            note = f"원문이 길어 앞 {TRANSLATE_MAX:,}자만 번역(전체 {len(ch.cand.text):,}자)"
        return ch.cand.path, tr, note

    with ThreadPoolExecutor(max_workers=4) as ex:
        done = {p: (tr, note) for p, tr, note in ex.map(one, uniq.values())}
    for ch in items:
        ch.translation, ch.translation_note = done.get(ch.cand.path, (None, None))
        if ch.translation:
            ch.warnings = check_numbers(ch.cand.text[:TRANSLATE_MAX], ch.translation, cr.country.lang)
    for act in {ch.cand.act_path for ch in items} - set(cr.acts):
        try:
            _, title = ctx.gl.list_folder(act, limit=1)
        except GlobalLawError:
            title = None
        title = title or (_act_title_from_parent(ctx, act) if act.startswith("japan/") else None)
        if title:
            cr.acts[act] = title
    # 법령 제목 번역(한 번에)
    acts = {a: t for a, t in cr.acts.items() if any(ch.cand.act_path == a for ch in items)}
    if acts:
        payload = json.dumps(acts, ensure_ascii=False)
        tr, _ = _translate_titles(ctx.app, payload)
        if tr:
            cr.act_titles_ko.update({k: v for k, v in tr.items() if k in acts and isinstance(v, str)})


def _translate_titles(app, payload: str):
    sha = hashlib.sha256(("titles|" + payload).encode("utf-8")).hexdigest()
    row = _q1(app, "SELECT text_out FROM translations WHERE text_sha256=? AND target_lang='ko-title'", (sha,))
    try:
        if row:
            text = row[0]
        else:
            r = app.llm.complete("translate", TITLE_SYSTEM, payload, max_tokens=800, expected_output_tokens=200)
            text = r.text
            with app.llm_lock:
                app.db.execute("INSERT OR REPLACE INTO translations(text_sha256, target_lang, provider, model, text_out, created_at) "
                               "VALUES(?,?,?,?,?,?)", (sha, "ko-title", r.provider, r.model, text,
                                                       datetime.now().isoformat(timespec="seconds")))
                app.db.commit()
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        return json.loads(t[t.find("{"): t.rfind("}") + 1]), None
    except Exception as e:  # 제목 번역 실패는 원어 제목만 보여 준다
        return None, str(e)


# ---------------------------------------------------------------------------
def run(app, plan: Plan, *, countries: list[str] | None = None, check_tier1: bool = True, translate_results: bool = True,
        progress=None, gl: GlobalLawClient | None = None) -> ForeignResult:
    countries = list(countries or DEFAULT)
    res = ForeignResult(plan)
    gl = gl or GlobalLawClient(app.db, db_lock=app.db_lock)
    enc = app.search_index().encoder
    ctx = _Ctx(app, gl, plan, enc, progress)
    t0 = time.perf_counter()
    with timed(app.db, "M3", "foreign.search", {"query": plan.query, "countries": countries}):
        tier1 = [c for c in TIER1 if c not in countries] if check_tier1 else []

        def full(code: str):
            try:
                cr, cands = gather(ctx, code)
                select(ctx, cr, cands)
                if translate_results:
                    translate(ctx, cr)
                if progress:
                    progress(f"{COUNTRIES[code].name_ko}: 완료", 3, 3)
                return code, cr
            except Exception as e:  # 한 나라의 실패가 전체를 멈추지 않게
                cr = CountryResult(code, status="오류", error=f"{type(e).__name__}: {e}")
                cr.subs = {s.id: SubResult("오류", note=str(e)) for s in plan.subtopics}
                return code, cr

        with ThreadPoolExecutor(max_workers=5) as ex:
            for code, cr in ex.map(full, countries):
                res.countries[code] = cr

        # 1순위: 가벼운 검색 → 유사 사례 판정
        for code in tier1:
            try:
                cr, cands = gather(ctx, code)
            except Exception as e:
                res.tier1_checked[code] = (False, 0, f"검색 오류: {type(e).__name__}: {e}")
                continue
            n = len(plan.subtopics)
            passed = sum(1 for s in plan.subtopics if cr.best_scores.get(s.id, 0) >= SIMILAR_MIN)
            ok = passed >= math.ceil(n / 2)
            res.tier1_checked[code] = (ok, passed, f"{passed}/{n}개 항목 유사도≥{SIMILAR_MIN}")
            if ok:
                select(ctx, cr, cands)
                if translate_results:
                    translate(ctx, cr)
                res.countries[code] = cr
    res.elapsed_s = time.perf_counter() - t0
    res.calls = gl.calls
    if res.elapsed_s > 600:
        res.warnings.append("10분을 넘었습니다(실패로 기록).")
    return res
