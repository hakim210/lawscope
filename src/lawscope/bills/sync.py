"""M1 의안 수집·색인 (PLAN §9).

대수별로:
  1) TVBPMBILL11 목록 → bills
  2) nzmimeepazxkubdpn PUBL_PROPOSER → 공동발의자 수
  3) ALLBILLV2 → 공포일·공포번호·PROC_STAGE_CD (BILL_ID 중복 제거)
  4) TVBPMCONFINFO(17대~) → 소위 심사
  5) BPMBILLSUMMARY(의안당 1회, 병렬) → 제안이유 원문
  6) 위원장 제안 의안 → BILL_ID_REF로 반영 폐기된 원안 연결
     (대안인데 의안명에 '(대안)'이 없는 경우가 있음. 예: 172169 정치개혁특별위원장 제안)
  7) 제안이유 색인(하이브리드 검색)
끝난 대수(현재 대수 이전)는 캐시를 계속 쓰고, 현재 대수는 목록을 max_age마다 새로 받는다.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from ..collectors._util import blank_to_none, date_to_int, parse_date
from ..collectors.assembly import AssemblyDailyLimit, AssemblyError, term_periods
from ..core.search import DocInput

CURRENT_AGE_MAX_AGE_S = 6 * 3600

# 진행 막대용 콜백: (작업 이름, 완료 수, 전체 수)
ProgressFn = Callable[[str, int, int], None]


def _noop(name: str, done: int, total: int) -> None:
    pass


@dataclass
class SyncReport:
    ages: list[int]
    bills: int = 0
    summaries_fetched: int = 0
    summaries_missing: int = 0
    alt_links: int = 0
    indexed_docs: int = 0
    stopped_reason: str | None = None
    seconds: float = 0.0
    per_age: dict = field(default_factory=dict)


def current_age(today: date | None = None) -> int:
    today = today or date.today()
    for t in term_periods():
        if t.start <= today <= t.end:
            return t.age
    return max(t.age for t in term_periods())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _upsert_bills(conn, rows: list[dict]) -> None:
    now = _now()
    conn.executemany(
        """INSERT INTO bills(bill_id, bill_no, age, name, proposer_kind, proposer_text, rep_proposer,
             propose_date, committee, cmt_result, cmt_date, law_result, law_date,
             plenary_result, plenary_date, pass_gubun, link_url, raw_json, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(bill_id) DO UPDATE SET bill_no=excluded.bill_no, age=excluded.age, name=excluded.name,
             proposer_kind=excluded.proposer_kind, proposer_text=excluded.proposer_text,
             rep_proposer=excluded.rep_proposer, propose_date=excluded.propose_date, committee=excluded.committee,
             cmt_result=excluded.cmt_result, cmt_date=excluded.cmt_date, law_result=excluded.law_result,
             law_date=excluded.law_date, plenary_result=excluded.plenary_result,
             plenary_date=excluded.plenary_date, pass_gubun=excluded.pass_gubun, link_url=excluded.link_url,
             raw_json=excluded.raw_json, updated_at=excluded.updated_at""",
        [(r["BILL_ID"], r.get("BILL_NO"), int(r["AGE"]), r.get("BILL_NAME"), r.get("PROPOSER_KIND"),
          r.get("PROPOSER"), r.get("RST_PROPOSER"), r.get("PROPOSE_DT"), r.get("CURR_COMMITTEE"),
          r.get("CMT_PROC_RESULT_CD"), r.get("CMT_PROC_DT"), r.get("LAW_PROC_RESULT_CD"), r.get("LAW_PROC_DT"),
          r.get("PROC_RESULT_CD"), r.get("PROC_DT"), r.get("PASS_GUBUN"), r.get("LINK_URL"),
          json.dumps(r, ensure_ascii=False), now) for r in rows],
    )
    conn.commit()


def sync_age(app, age: int, report: SyncReport, *, log: Callable[[str], None], summaries: bool, alt_links: bool,
             progress: ProgressFn = _noop) -> None:
    conn = app.db
    asm = app.assembly
    is_current = age == current_age()
    max_age = CURRENT_AGE_MAX_AGE_S if is_current else None
    stats: dict = {}

    # 1) 목록
    rows = [r for r, _ in asm.list_bills(age, max_age_s=max_age)]
    _upsert_bills(conn, rows)
    stats["bills"] = len(rows)
    report.bills += len(rows)
    log(f"[{age}대] 법률안 {len(rows)}건")

    # 2) 공동발의자(의원발의)
    co = []
    for r, _ in asm.iter_rows("nzmimeepazxkubdpn", {"AGE": str(age)}, max_age_s=max_age):
        names = [n.strip() for n in (r.get("PUBL_PROPOSER") or "").split(",") if n.strip()]
        co.append((r.get("BILL_ID"), ",".join(names), len(names)))
    conn.executemany(
        """INSERT INTO bill_co_proposers(bill_id, names, count) VALUES(?,?,?)
           ON CONFLICT(bill_id) DO UPDATE SET names=excluded.names, count=excluded.count""", co)
    conn.execute("""UPDATE bills SET co_proposer_count=(SELECT count FROM bill_co_proposers c WHERE c.bill_id=bills.bill_id)
                    WHERE age=? AND bill_id IN (SELECT bill_id FROM bill_co_proposers)""", (age,))
    conn.commit()
    stats["co_proposers"] = len(co)

    # 3) 공포·진행단계 (ALLBILLV2, 법률안만, 중복 제거)
    seen: dict[str, dict] = {}
    for r, _ in asm.iter_rows("ALLBILLV2", {"ERACO": f"제{age}대", "BILL_KND": "법률안"}, max_age_s=max_age):
        if r.get("BILL_ID") and r["BILL_ID"] not in seen:
            seen[r["BILL_ID"]] = r
    conn.executemany(
        "UPDATE bills SET prom_date=?, prom_no=?, prom_law_name=?, proc_stage_cd=? WHERE bill_id=?",
        [(blank_to_none(r.get("PROM_DT")), blank_to_none(r.get("PROM_NO")), blank_to_none(r.get("PROM_LAW_NM")),
          blank_to_none(r.get("PROC_STAGE_CD")), bid) for bid, r in seen.items()])
    conn.commit()
    stats["allbillv2_unique"] = len(seen)

    # 4) 소위 심사 (17대~)
    if age >= 17:
        sub = []
        for r, _ in asm.list_subcommittee(age):
            sub.append((r.get("BILL_ID"), r.get("COMMITTEE_NAME"), r.get("SUB_COMMITTEE_NAME"),
                        r.get("SUBMIT_DT"), r.get("PRESENT_DT"), r.get("PROC_DT"), r.get("PROC_RESULT_CD")))
        conn.executemany(
            """INSERT INTO bill_subcmt(bill_id, committee, sub_committee, submit_dt, present_dt, proc_dt, result)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT(bill_id) DO UPDATE SET committee=excluded.committee,
               sub_committee=excluded.sub_committee, submit_dt=excluded.submit_dt,
               present_dt=excluded.present_dt, proc_dt=excluded.proc_dt, result=excluded.result""", sub)
        conn.commit()
        stats["subcommittee"] = len(sub)

    # 5) 제안이유 (아직 없는 의안만)
    if summaries:
        todo = [r[0] for r in conn.execute(
            """SELECT b.bill_no FROM bills b LEFT JOIN bill_summaries s ON s.bill_no=b.bill_no
               WHERE b.age=? AND s.bill_no IS NULL""", (age,))]
        log(f"[{age}대] 제안이유 받기 {len(todo)}건")
        fetched = missing = 0
        workers = int(app.config.get("assembly.workers") or 4)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(asm.get_summary, no): no for no in todo}
            try:
                progress(f"{age}대 제안이유", 0, len(todo))
                for i, fut in enumerate(as_completed(futs), 1):
                    progress(f"{age}대 제안이유", i, len(todo))
                    no = futs[fut]
                    text, _ = fut.result()
                    with app.db_lock:
                        conn.execute("INSERT OR REPLACE INTO bill_summaries(bill_no, text, fetched_at) VALUES(?,?,?)",
                                     (no, text, _now()))
                    if text:
                        fetched += 1
                    else:
                        missing += 1
                    if i % 500 == 0:
                        with app.db_lock:
                            conn.commit()
            except AssemblyDailyLimit:
                for f in futs:
                    f.cancel()
                conn.commit()
                raise
        conn.commit()
        report.summaries_fetched += fetched
        report.summaries_missing += missing
        stats["summaries_fetched"] = fetched
        stats["summaries_missing"] = missing

    # 6) 대안 ↔ 반영 폐기 원안
    if alt_links:
        alts = conn.execute(
            # 이미 원안이 연결된 대안은 다시 조회하지 않는다(반영 폐기 목록은 대안 제안 시점에 정해짐)
            "SELECT bill_id FROM bills WHERE age=? AND proposer_kind='위원장' "
            "AND bill_id NOT IN (SELECT alt_bill_id FROM bill_alt_links)", (age,)).fetchall()
        links = 0
        for n_alt, (alt_id,) in enumerate(alts, 1):
            progress(f"{age}대 대안 연결", n_alt, len(alts))
            for r in asm.list_absorbed_bills(alt_id, age):
                if r.get("BILL_ID") and r["BILL_ID"] != alt_id:
                    conn.execute("INSERT OR IGNORE INTO bill_alt_links(orig_bill_id, alt_bill_id, source) VALUES(?,?,?)",
                                 (r["BILL_ID"], alt_id, "TVBPMBILL11.BILL_ID_REF"))
                    links += 1
        conn.commit()
        report.alt_links += links
        stats["alternatives"] = len(alts)
        stats["alt_links"] = links
        log(f"[{age}대] 대안 {len(alts)}건, 반영 폐기 연결 {links}건")
    report.per_age[age] = stats


def index_bills(app, ages: list[int], *, log: Callable[[str], None], reindex: bool = False,
                progress: ProgressFn = _noop) -> int:
    """제안이유가 바뀌었거나 아직 색인되지 않은 의안만 색인한다. reindex=True면 해당 대수를 모두 다시 색인."""
    conn = app.db
    idx = app.search_index()
    if reindex:
        with app.db_lock:
            conn.execute(f"UPDATE documents SET text='' WHERE doc_type='bill' AND grp IN ({','.join('?' * len(ages))})", ages)
            conn.commit()
    q = f"""SELECT b.bill_id, b.age, b.propose_date, s.text FROM bills b
            JOIN bill_summaries s ON s.bill_no=b.bill_no
            LEFT JOIN documents d ON d.doc_type='bill' AND d.doc_key=b.bill_id
            WHERE b.age IN ({','.join('?' * len(ages))}) AND s.text IS NOT NULL AND s.text != ''
              AND (d.text IS NULL OR d.text != s.text)"""
    rows = conn.execute(q, ages).fetchall()
    log(f"색인 대상 {len(rows)}건")
    docs = (DocInput(r[0], r[3], r[1], date_to_int(parse_date(r[2]))) for r in rows)
    progress("색인", 0, len(rows))
    stats = idx.index_documents("bill", docs, progress=lambda n: progress("색인", n, len(rows)))
    return stats.docs


def sync_bills(app, ages: list[int], *, summaries: bool = True, alt_links: bool = True, index: bool = True,
               reindex: bool = False, log: Callable[[str], None] = print, progress: ProgressFn = _noop) -> SyncReport:
    t0 = datetime.now()
    report = SyncReport(ages=list(ages))
    try:
        for age in ages:
            sync_age(app, age, report, log=log, summaries=summaries, alt_links=alt_links, progress=progress)
    except AssemblyDailyLimit as e:
        report.stopped_reason = f"호출 한도 도달({e.code}). 다음 실행 때 이어서 수집합니다."
        log(report.stopped_reason)
    except AssemblyError as e:
        report.stopped_reason = f"국회 API 오류: {e}"
        log(report.stopped_reason)
    if index:
        report.indexed_docs = index_bills(app, ages, log=log, reindex=reindex, progress=progress)
    report.seconds = (datetime.now() - t0).total_seconds()
    return report


@dataclass
class AgeStatus:
    age: int
    bills: int
    summaries_done: int  # 제안이유 조회 완료(원문 없음 포함)
    summaries_text: int  # 원문 있음
    indexed: int


def sync_status(conn) -> list[AgeStatus]:
    """DB에 쌓인 양으로 수집·색인 진행률을 계산한다(수집 중에도 읽기만 하므로 안전)."""
    out = []
    for t in term_periods():
        bills = conn.execute("SELECT COUNT(*) FROM bills WHERE age=?", (t.age,)).fetchone()[0]
        done, text = conn.execute(
            """SELECT COUNT(s.bill_no), COALESCE(SUM(CASE WHEN s.text IS NOT NULL AND s.text != '' THEN 1 ELSE 0 END),0)
               FROM bills b JOIN bill_summaries s ON s.bill_no=b.bill_no WHERE b.age=?""", (t.age,)).fetchone()
        idx = conn.execute("SELECT COUNT(*) FROM documents WHERE doc_type='bill' AND grp=? AND text != ''",
                           (t.age,)).fetchone()[0]
        out.append(AgeStatus(t.age, bills, done, text, idx))
    return out
