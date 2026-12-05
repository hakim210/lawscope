"""현재 진행 단계(현재 스탠스)와 의결날짜 판정 (PLAN §9).

원천 값을 그대로 쓰고, 어느 필드에서 왔는지(basis)를 함께 돌려준다.
ALLBILLV2.PROC_STAGE_CD는 다른 결과 필드와 어긋나는 경우가 있어(api_notes §1.5) 보조로만 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.models import Status

FINAL_RESULTS = ("원안가결", "수정가결", "부결", "폐기", "대안반영폐기", "수정안반영폐기", "임기만료폐기", "철회")
PLENARY_DECIDED = ("원안가결", "수정가결", "부결", "폐기")
CMT_TERMINAL = ("대안반영폐기", "수정안반영폐기", "폐기", "철회")


@dataclass
class StageResult:
    value: str | None
    status: Status
    basis: str | None


def _v(row: dict, key: str):
    val = row.get(key)
    if isinstance(val, str) and not val.strip():
        return None
    return val


def compute_stage(row: dict, subcmt: dict | None = None, proc_stage_cd: str | None = None) -> StageResult:
    """row: TVBPMBILL11 행. subcmt: TVBPMCONFINFO 행(있으면). proc_stage_cd: ALLBILLV2 값(보조)."""
    res = _v(row, "PROC_RESULT_CD")
    if res:
        return StageResult(res, Status.OK, "PROC_RESULT_CD(본회의 심의결과)")
    if _v(row, "LAW_PROC_DT"):
        r = _v(row, "LAW_PROC_RESULT_CD")
        return StageResult("본회의 부의" + (f" (법사위 {r})" if r else ""), Status.OK, "LAW_PROC_DT(법사위 처리일)")
    if _v(row, "LAW_PRESENT_DT") or _v(row, "LAW_SUBMIT_DT"):
        return StageResult("법사위 체계자구심사", Status.OK, "LAW_PRESENT_DT/LAW_SUBMIT_DT(법사위 상정·회부일)")
    if _v(row, "CMT_PROC_DT"):
        r = _v(row, "CMT_PROC_RESULT_CD")
        if r in CMT_TERMINAL:
            return StageResult(r, Status.OK, "CMT_PROC_RESULT_CD(소관위 처리결과)")
        return StageResult("소관위 의결" + (f" ({r})" if r else ""), Status.OK, "CMT_PROC_DT(소관위 처리일)")
    if subcmt and (subcmt.get("present_dt") or subcmt.get("submit_dt")):
        return StageResult("소위 심사", Status.OK, "TVBPMCONFINFO(소위 회부·상정일)")
    if _v(row, "CMT_PRESENT_DT"):
        return StageResult("소관위 상정", Status.OK, "CMT_PRESENT_DT(소관위 상정일)")
    if _v(row, "COMMITTEE_DT"):
        return StageResult("소관위 회부", Status.OK, "COMMITTEE_DT(소관위 회부일)")
    if proc_stage_cd:
        return StageResult(proc_stage_cd, Status.OK, "PROC_STAGE_CD(ALLBILLV2, 보조)")
    if _v(row, "PROPOSE_DT"):
        return StageResult("접수", Status.OK, "PROPOSE_DT(제안일)만 있음")
    return StageResult(None, Status.UNVERIFIED, None)


def plenary_date(row: dict) -> tuple[str | None, Status, str | None]:
    """의결날짜: 본회의 의결일. 본회의 의결이 없으면 '해당 없음'(사유 표시)."""
    res = _v(row, "PROC_RESULT_CD")
    dt = _v(row, "PROC_DT")
    if res in PLENARY_DECIDED:
        if dt:
            return dt, Status.OK, None
        return None, Status.UNVERIFIED, "본회의 결과는 있으나 처리일 없음"
    if res:
        return None, Status.NA, res  # 대안반영폐기·임기만료폐기·철회 등
    return None, Status.NA, "계류 중"
