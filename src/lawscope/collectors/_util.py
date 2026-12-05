"""수집기 공통 정규화 함수."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

_DATE_RE = re.compile(r"(\d{4})\s*[-./]?\s*(\d{1,2})\s*[-./]?\s*(\d{1,2})")


def parse_date(value: Any) -> date | None:
    """'2026-12-04', '2026.12.04', '20261204', '2024. 5. 30.' 등을 date로. 실패하면 None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = _DATE_RE.search(s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def date_to_int(d: date | None) -> int | None:
    return int(d.strftime("%Y%m%d")) if d else None


def norm_prom_no(value: Any) -> int | None:
    """공포번호 정규화: '04739' / '4739' / '제4739호' → 4739. 국회 PROM_NO와 법제처 공포번호 비교용."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return int(digits) if digits else None


def as_list(x: Any) -> list:
    """법제처 응답: 결과가 1건이면 배열 대신 객체로 온다(api_notes §2.1)."""
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]


def blank_to_none(v: Any) -> Any:
    if isinstance(v, str) and not v.strip():
        return None
    return v
