"""연혁 회차 ↔ 국회 의안 연결 (PLAN §10-6~8).

1) 확정: 법제처 공포일자·공포번호 = 국회 PROM_DT·PROM_NO (정규화 후). match_basis에 쓴 필드를 남긴다.
2) 후보: 국회 데이터에 공포번호가 비어 있는 경우(예: 15대 다수)만, 법률명이 같고 본회의 의결일이
   공포일 이전 60일 이내인 가결 의안을 "후보"로 표시한다. 확정하지 않는다.
타법개정 회차의 공포번호는 '개정한 다른 법률'의 공포번호이므로 같은 규칙으로 그 법률의 의안이 연결된다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..core.models import Status

PASSED = ("원안가결", "수정가결")
CANDIDATE_WINDOW_DAYS = 60


@dataclass
class BillRef:
    bill_id: str
    bill_no: str
    name: str
    age: int | None
    proposer: str | None
    propose_date: str | None
    plenary_result: str | None
    plenary_date: str | None
    link: str | None

    def label(self) -> str:
        return f"{self.bill_no} {self.name}"


@dataclass
class BillMatch:
    status: Status
    bills: list[BillRef] = field(default_factory=list)
    basis: str = ""
    candidate: bool = False  # True면 확정이 아닌 후보

    def display(self) -> str:
        if not self.bills:
            return f"{self.status.value}({self.basis})" if self.basis else self.status.value
        names = "; ".join(b.label() for b in self.bills)
        return f"후보: {names}" if self.candidate else names


def _ref(r) -> BillRef:
    return BillRef(bill_id=r["bill_id"], bill_no=r["bill_no"], name=r["name"], age=r["age"],
                   proposer=r["proposer_text"], propose_date=r["propose_date"], plenary_result=r["plenary_result"],
                   plenary_date=r["plenary_date"], link=r["link_url"])


_ALT = re.compile(r"\(대안\)\s*$")
_REV = re.compile(r"(?:중\s*개정|일부\s*개정|전부\s*개정|개정)\s*법률\s*$")


def law_name_key(name: str | None) -> str:
    """'공직선거및선거부정방지법중개정법률안(대안)' → '공직선거및선거부정방지법',
    'OO에관한법률안' → 'OO에관한법률'. 공백·가운뎃점 차이는 무시한다."""
    t = _ALT.sub("", (name or "").strip()).strip()
    if t.endswith("안"):
        t = t[:-1]
    t = _REV.sub("", t).strip()
    return re.sub(r"[\s·ㆍ]", "", t)


def bill_age_range(conn) -> tuple[int, int] | None:
    r = conn.execute("SELECT MIN(age), MAX(age) FROM bills").fetchone()
    return (r[0], r[1]) if r and r[0] is not None else None


def match_bills(conn, prom_date: date | None, prom_no_int: int | None, law_names: list[str]) -> BillMatch:
    """law_names: 대조에 쓸 법률명들(그 회차의 법령명, 타법개정이면 개정한 법률명)."""
    if prom_date is None or prom_no_int is None:
        return BillMatch(Status.UNVERIFIED, basis="법제처 공포일자·공포번호 없음")
    rows = conn.execute(
        "SELECT * FROM bills WHERE prom_date=? AND CAST(prom_no AS INTEGER)=?", (prom_date.isoformat(), prom_no_int)
    ).fetchall()
    keys = {law_name_key(n) for n in law_names if n}
    if rows:
        refs = [_ref(r) for r in rows]
        name_ok = any(law_name_key(r["prom_law_name"]) in keys or law_name_key(r["name"]) in keys for r in rows)
        basis = "공포일자+공포번호 일치" + (" (법률명도 일치)" if name_ok else " (법률명은 표기가 달라 대조 못 함)")
        return BillMatch(Status.OK, refs, basis)
    # 국회 데이터 수집 범위 밖
    rng = bill_age_range(conn)
    first = conn.execute("SELECT MIN(propose_date) FROM bills").fetchone()[0]
    if first and prom_date.isoformat() < first:
        return BillMatch(Status.UNVERIFIED, basis=f"의안 데이터 수집 범위({rng[0]}대~) 이전" if rng else "의안 데이터 없음")
    # 후보: 같은 법률명, 공포번호가 비어 있는 가결 의안, 의결일이 공포일 이전 60일 이내
    lo = (prom_date - timedelta(days=CANDIDATE_WINDOW_DAYS)).isoformat()
    cands = conn.execute(
        f"""SELECT * FROM bills WHERE (prom_no IS NULL OR prom_no='') AND plenary_result IN ({','.join('?' * len(PASSED))})
            AND plenary_date BETWEEN ? AND ?""", (*PASSED, lo, prom_date.isoformat())).fetchall()
    cands = [r for r in cands if law_name_key(r["name"]) in keys]
    if cands:
        return BillMatch(Status.UNVERIFIED, [_ref(r) for r in cands], candidate=True,
                         basis=f"국회 데이터에 공포번호 없음 → 법률명 일치 + 의결일이 공포일 전 {CANDIDATE_WINDOW_DAYS}일 이내 (후보, 확인 필요)")
    return BillMatch(Status.UNVERIFIED, basis="공포번호가 같은 의안 없음")


def absorbed_bills(conn, alt_bill_id: str) -> list[BillRef]:
    rows = conn.execute(
        "SELECT b.* FROM bill_alt_links l JOIN bills b ON b.bill_id=l.orig_bill_id WHERE l.alt_bill_id=? ORDER BY b.bill_no",
        (alt_bill_id,)).fetchall()
    return [_ref(r) for r in rows]


def bill_summary_text(conn, bill_no: str) -> str | None:
    r = conn.execute("SELECT text FROM bill_summaries WHERE bill_no=?", (bill_no,)).fetchone()
    return r[0] if r else None
