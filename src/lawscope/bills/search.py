"""M1 의안 검색: 하이브리드 검색 → 표 (PROMPT §4, PLAN §9)."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date

from ..collectors._util import date_to_int, parse_date
from ..collectors.assembly import ages_for_range, term_periods
from ..core.models import EvidenceSentence, Field, Status
from ..core.search import Filters
from ..core.timing import timed
from .stage import compute_stage, plenary_date
from .summary import summarize

COLUMNS = [
    ("bill_no", "의안번호"), ("name", "의안명"), ("proposer", "발의자"), ("propose_date", "발의날짜"),
    ("stage", "현재 스탠스"), ("plenary_date", "의결날짜"), ("summary", "법안내용 요약"),
    ("relevance", "관련도"), ("evidence", "근거 문장"), ("link", "링크"),
]


@dataclass
class PeriodSpec:
    from_term: int | None = None
    to_term: int | None = None
    from_date: date | None = None
    to_date: date | None = None

    def ages(self) -> list[int]:
        all_ages = [t.age for t in term_periods()]
        lo = self.from_term or min(all_ages)
        hi = self.to_term or max(all_ages)
        by_term = [a for a in all_ages if lo <= a <= hi]
        if self.from_date or self.to_date:
            by_date = set(ages_for_range(self.from_date, self.to_date))
            return [a for a in by_term if a in by_date]
        return by_term

    def describe(self) -> str:
        parts = []
        if self.from_term or self.to_term:
            parts.append(f"제{self.from_term or 13}대~제{self.to_term or 22}대")
        if self.from_date or self.to_date:
            parts.append(f"제안일 {self.from_date or '처음'} ~ {self.to_date or '현재'}")
        return " 그리고 ".join(parts) if parts else "전체 기간(제13대~제22대)"


@dataclass
class BillRow:
    bill_id: str
    bill_no: str
    name: str
    proposer: str
    propose_date: str | None
    stage: Field[str]
    stage_basis: str | None
    plenary_date: Field[str]
    summary: Field[str]
    relevance: float
    evidence: list[EvidenceSentence]
    link: str | None
    alt_bill_no: Field[str]
    age: int | None = None

    def as_display(self) -> dict:
        stage = self.stage.display()
        if self.alt_bill_no.value:
            stage += f" (반영 대안: {self.alt_bill_no.value})"
        summ = self.summary.value if self.summary.value else self.summary.display()
        if self.summary.value and self.summary.note:
            summ += f"\n{self.summary.note}"
        return {
            "bill_no": self.bill_no, "name": self.name, "proposer": self.proposer,
            "propose_date": self.propose_date or "미확인", "stage": stage,
            "plenary_date": self.plenary_date.display(), "summary": summ,
            "relevance": f"{self.relevance:.1f}", "evidence": [f"“{e.text}”" for e in self.evidence] or ["미확인"],
            "link": self.link or "미확인",
        }


@dataclass
class BillSearchResult:
    query: str
    period: PeriodSpec
    rows: list[BillRow]
    warnings: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    data_as_of: str | None = None

    def footer(self) -> list[str]:
        lines = [f"질의: {self.query} / 기간: {self.period.describe()} / 결과 {len(self.rows)}건 / 소요 {self.elapsed_s:.1f}초"]
        lines += self.warnings
        lines.append(f"출처: 국회 열린국회정보 OpenAPI(TVBPMBILL11, BPMBILLSUMMARY, ALLBILLV2, nzmimeepazxkubdpn, TVBPMCONFINFO). "
                     f"수집 기준: {self.data_as_of or '미확인'}")
        if any(r.summary.value for r in self.rows):
            lines.append("요약은 LLM이 제안이유 원문으로 생성한 것이며, 근거 문장은 원문에서 그대로 발췌한 것입니다.")
        else:
            lines.append("근거 문장은 제안이유 원문에서 그대로 발췌한 것입니다.")
        return lines


_SUPPORTERS = re.compile(r"외\s*(\d+)\s*인")


def proposer_display(b: dict) -> str:
    """대표발의자 + 공동발의자 수. 옛 국회의 '외 N인'(찬성자)은 원문 표기에서 읽어 따로 표시."""
    kind = b["proposer_kind"]
    if kind == "위원장":
        # 의안명에 '(대안)'이 있어야 대안. 없으면 위원회가 직접 제안한 위원회안(예: 172169)
        tag = "위원회 대안" if "(대안)" in (b.get("name") or "") else "위원회안"
        return f"{b['proposer_text'] or '위원장'}({tag})"
    if kind == "정부":
        return "정부"
    rep = b["rep_proposer"] or (b["proposer_text"] or "미확인")
    n = b["co_proposer_count"]
    m = _SUPPORTERS.search(b["proposer_text"] or "")
    supporters = f", 찬성자 {m.group(1)}인" if m else ""
    if n is None:
        return f"{rep} (공동발의자 수 미확인{supporters})"
    if n == 0 and supporters:
        return f"{rep} (공동발의자 없음{supporters})"
    return f"{rep} 외 {n}인" + (f" ({supporters[2:]})" if supporters else "")


def _allowed_keys(conn, ages: list[int], status: list[str] | None, kinds: list[str] | None) -> set[str] | None:
    if not status and not kinds:
        return None
    sql = f"SELECT bill_id FROM bills WHERE age IN ({','.join('?' * len(ages))})"
    args: list = list(ages)
    if kinds:
        sql += f" AND proposer_kind IN ({','.join('?' * len(kinds))})"
        args += kinds
    if status:
        conds = []
        for s in status:
            if s == "계류":
                conds.append("plenary_result IS NULL")
            else:
                conds.append("plenary_result = ?")
                args.append(s)
        sql += " AND (" + " OR ".join(conds) + ")"
    return {r[0] for r in conn.execute(sql, args)}


def search_bills(app, query: str, period: PeriodSpec | None = None, *, top_n: int = 20,
                 status: list[str] | None = None, proposer_kind: list[str] | None = None,
                 with_summary: bool = True, summary_workers: int = 4) -> BillSearchResult:
    period = period or PeriodSpec()
    conn = app.db
    result = BillSearchResult(query=query, period=period, rows=[])
    with timed(conn, "M1", "bills.search", {"query": query, "period": period.describe()}) as info:
        ages = period.ages()
        if not ages:
            result.warnings.append("대수와 날짜 범위가 겹치지 않아 검색할 기간이 없습니다.")
            return result
        indexed = {r[0] for r in conn.execute("SELECT DISTINCT grp FROM documents WHERE doc_type='bill'")}
        not_ready = [a for a in ages if a not in indexed]
        if not_ready:
            result.warnings.append(f"색인되지 않은 대수: {', '.join(map(str, not_ready))}대 (lawscope bills sync 필요)")
        f = Filters(grp_in=ages, day_from=date_to_int(period.from_date), day_to=date_to_int(period.to_date),
                    allowed_keys=_allowed_keys(conn, ages, status, proposer_kind))
        idx = app.search_index()
        qvec = idx.encode_query(query)
        hits = idx.search(query, "bill", top_k=top_n, filters=f, query_vec=qvec)

        rows_by_id = {}
        if hits:
            ids = [h.doc_key for h in hits]
            q = f"""SELECT b.*, s.text AS summary_text,
                      (SELECT a.bill_no FROM bill_alt_links l JOIN bills a ON a.bill_id=l.alt_bill_id
                        WHERE l.orig_bill_id=b.bill_id LIMIT 1) AS alt_no,
                      sc.present_dt AS sc_present, sc.submit_dt AS sc_submit
                    FROM bills b LEFT JOIN bill_summaries s ON s.bill_no=b.bill_no
                    LEFT JOIN bill_subcmt sc ON sc.bill_id=b.bill_id
                    WHERE b.bill_id IN ({','.join('?' * len(ids))})"""
            rows_by_id = {r["bill_id"]: dict(r) for r in conn.execute(q, ids)}

        summaries: dict[str, Field[str]] = {}
        if with_summary and hits:
            def _s(bid: str) -> tuple[str, Field[str]]:
                b = rows_by_id.get(bid)
                return bid, (summarize(app, b["bill_no"], b["summary_text"]) if b else Field.missing())
            with ThreadPoolExecutor(max_workers=summary_workers) as ex:
                summaries = dict(ex.map(_s, [h.doc_key for h in hits]))

        for h in hits:
            b = rows_by_id.get(h.doc_key)
            if not b:
                continue
            raw = json.loads(b["raw_json"]) if b["raw_json"] else {}
            st = compute_stage(raw, {"present_dt": b["sc_present"], "submit_dt": b["sc_submit"]}, b["proc_stage_cd"])
            pdt, pstat, pnote = plenary_date(raw)
            if b["plenary_result"] == "대안반영폐기":
                alt = Field.ok(b["alt_no"]) if b["alt_no"] else Field.missing(note="대안 연결 데이터 없음")
            else:
                alt = Field.missing(Status.NA)
            result.rows.append(BillRow(
                bill_id=b["bill_id"], bill_no=b["bill_no"], name=b["name"], proposer=proposer_display(b),
                propose_date=b["propose_date"],
                stage=Field(value=st.value, status=st.status), stage_basis=st.basis,
                plenary_date=Field(value=pdt, status=pstat, note=pnote),
                summary=summaries.get(h.doc_key, Field.missing(note="요약 생략")),
                relevance=h.relevance, evidence=idx.select_evidence(query, "bill", h.doc_key, k=2, query_vec=qvec),
                link=b["link_url"], alt_bill_no=alt, age=b["age"],
            ))
        row = conn.execute("SELECT MAX(updated_at) FROM bills").fetchone()
        result.data_as_of = row[0] if row else None
        info["results"] = len(result.rows)
    result.elapsed_s = info["duration_s"]
    return result


def parse_term_range(text: str | None) -> tuple[int | None, int | None]:
    """'13-21' → (13, 21), '21' → (21, 21)."""
    if not text:
        return None, None
    if "-" in text:
        a, b = text.split("-", 1)
        return int(a), int(b)
    return int(text), int(text)


def to_date(text: str | None) -> date | None:
    if not text:
        return None
    d = parse_date(text)
    if d is None:
        raise ValueError(f"날짜 형식을 알 수 없습니다: {text} (예: 2020-01-31)")
    return d
