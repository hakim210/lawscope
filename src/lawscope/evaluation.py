"""평가 실행 (eval/README.md 형식). M1 구현, M2는 마일스톤 4에서 추가.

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
            out.append(TopicResult(t["topic_id"], "M2", t["query"], note="M2 평가는 마일스톤 4에서 구현"))
        else:
            out.append(TopicResult(t.get("topic_id", "?"), mod or "?", t.get("query", ""), note="알 수 없는 module"))
    return out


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
