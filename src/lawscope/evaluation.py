"""평가 실행 (eval/README.md 형식). M1·M2·M3.

이 모듈은 cli처럼 기능 모듈(bills/history)을 조립하는 최상위 모듈이다.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

LIMITS_S = {"M1": 300, "M2": 300, "M3": 600}
FAIL_S = 600


@dataclass
class TopicResult:
    topic_id: str
    module: str
    query: str
    measured: dict = field(default_factory=dict)
    seconds: float = 0.0
    note: str = ""

    @property
    def verdict(self) -> str:
        if self.seconds > FAIL_S:
            return "실패(10분 초과)"
        return "목표 이내" if self.seconds <= LIMITS_S.get(self.module, FAIL_S) else "목표 초과"


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def run_eval(app, answers_dir: Path, top_n: int = 20, with_summary: bool = True) -> list[TopicResult]:
    from .bills.search import PeriodSpec, search_bills, to_date

    topics = _read_csv(answers_dir / "topics.csv")
    m1 = _read_csv(answers_dir / "m1_answers.csv")
    m2 = _read_csv(answers_dir / "m2_answers.csv")
    m3 = _read_csv(answers_dir / "m3_answers.csv")
    out: list[TopicResult] = []
    for t in topics:
        mod = t.get("module", "").upper()
        if mod == "M1":
            rel = {r["bill_no"] for r in m1 if r.get("topic_id") == t["topic_id"] and r.get("relevant", "1") != "0"}
            period = PeriodSpec(int(t["from_term"]) if t.get("from_term") else None,
                                int(t["to_term"]) if t.get("to_term") else None,
                                to_date(t.get("from_date")), to_date(t.get("to_date")))
            res = search_bills(app, t["query"], period, top_n=top_n, with_summary=with_summary)
            got = [r.bill_no for r in res.rows]
            found = [b for b in got if b in rel]
            tr = TopicResult(t["topic_id"], "M1", t["query"], seconds=res.elapsed_s)
            tr.measured = {"정답 수": len(rel), f"상위{top_n} 중 찾은 건수": len(found),
                           "관련 없는 건수": len(got) - len(found),
                           "재현율": f"{len(found) / len(rel):.0%}" if rel else "정답 없음"}
            if not rel:
                tr.note = "m1_answers.csv에 이 주제의 정답이 없음"
            out.append(tr)
        elif mod == "M2":
            out.append(_eval_m2(app, t, [r for r in m2 if r.get("topic_id") == t["topic_id"]]))
        elif mod == "M3":
            out.append(_eval_m3(app, t, [r for r in m3 if r.get("topic_id") == t["topic_id"]]))
        else:
            out.append(TopicResult(t.get("topic_id", "?"), mod or "?", t.get("query", ""), note="알 수 없는 module"))
    return out


def _eval_m2(app, t: dict, answers: list[dict]) -> TopicResult:
    """개정 회차(공포일·공포번호)별로 도구가 연결한 가결 의안이 정답 의안번호와 같은지 센다.
    도구의 '후보'(공포번호 없는 의안을 법률명·의결일로 고른 것)는 일치로 세지 않고 따로 센다."""
    from .collectors._util import norm_prom_no, parse_date
    from .collectors.moleg import MolegError
    from .history.trace import HistoryError, trace

    tr = TopicResult(t["topic_id"], "M2", t["query"])
    try:
        res = trace(app, t["query"], with_predecessors=True)
    except (HistoryError, MolegError) as e:  # 법령 없음, 법제처 인증 실패 등 → 표에 사유를 남긴다
        tr.note = str(e)
        return tr
    tr.seconds = res.elapsed_s
    by_key = {(e.version.prom_date, e.version.prom_no_int): e for e in res.timeline}
    ok = wrong = unlinked = cand_ok = missing_ver = 0
    details = []
    for a in answers:
        key = (parse_date(a.get("prom_date")), norm_prom_no(a.get("prom_no")))
        e = by_key.get(key)
        want = (a.get("bill_no") or "").strip()
        if e is None:
            missing_ver += 1
            details.append(f"{a.get('prom_date')} 제{a.get('prom_no')}호: 연혁에 없음")
            continue
        got = [b.bill_no for b in e.match.bills]
        if not want:  # 정답이 '의안 없음'(타법개정 등)
            if not got or e.match.candidate:
                ok += 1
            else:
                wrong += 1
                details.append(f"{key[0]} 제{key[1]}호: 정답 없음, 도구 {got}")
        elif e.match.candidate:
            cand_ok += want in got
            unlinked += 1
            details.append(f"{key[0]} 제{key[1]}호: 도구는 후보만 제시 {got}")
        elif want in got:
            ok += 1
        elif not got:
            unlinked += 1
            details.append(f"{key[0]} 제{key[1]}호: 도구 미연결(정답 {want})")
        else:
            wrong += 1
            details.append(f"{key[0]} 제{key[1]}호: 정답 {want}, 도구 {got}")
    tr.measured = {"정답 회차 수": len(answers), "일치": ok, "불일치": wrong, "도구 미연결": unlinked,
                   "후보가 정답과 같음": cand_ok, "연혁에 없는 회차": missing_ver}
    if not answers:
        tr.note = "m2_answers.csv에 이 주제의 정답이 없음"
    elif details:
        tr.note = "; ".join(details[:10]) + (" …" if len(details) > 10 else "")
    return tr


def _norm_num(x: str) -> str:
    return "".join((x or "").split()).rstrip(".").lower()


def _eval_m3(app, t: dict, answers: list[dict]) -> TopicResult:
    """정답 조문 중 도구가 그 국가·하위 항목에서 고른 비율, 고른 조문 중 번호를 원문에서 읽은 비율."""
    from .foreign.countries import DEFAULT, TIER1
    from .foreign.decompose import decompose
    from .foreign.search import run

    tr = TopicResult(t["topic_id"], "M3", t["query"])
    subs = [x.strip() for x in (t.get("subtopics") or "").split(";") if x.strip()] or None
    codes = [x.strip() for x in (t.get("countries") or "").split(",") if x.strip()] or list(DEFAULT)
    try:
        plan = decompose(app, t["query"], codes + [c for c in TIER1 if c not in codes], subs)
        res = run(app, plan, countries=codes, check_tier1=False)
    except Exception as e:
        tr.note = f"{type(e).__name__}: {e}"
        return tr
    tr.seconds = res.elapsed_s
    by_name = {s.ko: s.id for s in plan.subtopics}
    found, details = 0, []
    for a in answers:
        cr = res.countries.get(a.get("country", ""))
        sid = by_name.get(a.get("subtopic", ""))
        sr = cr.subs.get(sid) if cr and sid else None
        got = [_norm_num(c.cand.label) for c in (sr.chosen if sr else [])]
        want = _norm_num(a.get("number", ""))
        if want and any(g == want or g.startswith(want) or want.startswith(g) for g in got):
            found += 1
        else:
            details.append(f"{a.get('country')}/{a.get('subtopic')}: 정답 {a.get('number')}, 도구 {[c.cand.label for c in (sr.chosen if sr else [])] or (sr.status if sr else '없음')}")
    chosen = [c for cr in res.countries.values() for sr in cr.subs.values() for c in sr.chosen]
    from_data = sum(1 for c in chosen if c.cand.label_from_data)
    tr.measured = {"정답 조문 수": len(answers), "찾은 수": found,
                   "찾은 비율": f"{found / len(answers):.0%}" if answers else "정답 없음",
                   "번호 원문 일치 비율": f"{from_data / len(chosen):.0%}" if chosen else "고른 조문 없음"}
    tr.note = "; ".join(details[:8]) if details else ("m3_answers.csv에 이 주제의 정답이 없음" if not answers else "")
    return tr


def write_report(results: list[TopicResult], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"eval_{datetime.now():%Y%m%d_%H%M}.md"
    lines = [f"# 평가 결과 ({datetime.now():%Y-%m-%d %H:%M})", "",
             "| 주제 | 모듈 | 질의 | 측정 | 소요(초) | 판정 | 비고 |", "|---|---|---|---|---|---|---|"]
    for r in results:
        m = ", ".join(f"{k} {v}" for k, v in r.measured.items())
        lines.append(f"| {r.topic_id} | {r.module} | {r.query} | {m} | {r.seconds:.1f} | {r.verdict} | {r.note} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
