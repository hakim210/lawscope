"""국회 열린국회정보 Open API 수집기 (api_notes §1).

서비스코드와 필드명은 api_notes.md에서 공식 명세서·실제 응답으로 확인한 것만 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterator

from ..core.http import FetchResult, HttpClient
from ..core.models import Source

BASE = "https://open.assembly.go.kr/portal/openapi/"
PROVIDER = "assembly"


class AssemblyError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class AssemblyKeyError(AssemblyError):
    """키 누락·무효·사용 제한 (ERROR-290, ERROR-990, INFO-300)."""


class AssemblyDailyLimit(AssemblyError):
    """일별 트래픽 초과 (ERROR-337) 또는 로컬 하루 호출 상한 도달."""


KEY_ERRORS = {"ERROR-290", "ERROR-990", "INFO-300"}


def parse_response(service: str, data: Any) -> tuple[int, list[dict]]:
    """응답 JSON → (list_total_count, rows). 데이터 없음(INFO-200)은 (0, [])."""
    if isinstance(data, dict) and "RESULT" in data and service not in data:
        code = data["RESULT"].get("CODE", "")
        msg = data["RESULT"].get("MESSAGE", "")
        if code == "INFO-200":
            return 0, []
        if code in KEY_ERRORS:
            raise AssemblyKeyError(code, msg)
        if code == "ERROR-337":
            raise AssemblyDailyLimit(code, msg)
        raise AssemblyError(code, msg)
    body = data.get(service) if isinstance(data, dict) else None
    if not isinstance(body, list) or not body:
        raise AssemblyError("PARSE", f"예상하지 못한 응답 구조: {str(data)[:200]}")
    head = body[0].get("head", [])
    total = 0
    code = "INFO-000"
    for h in head:
        if "list_total_count" in h:
            total = int(h["list_total_count"])
        if "RESULT" in h:
            code = h["RESULT"].get("CODE", code)
            if code != "INFO-000":
                raise AssemblyError(code, h["RESULT"].get("MESSAGE", ""))
    rows = body[1].get("row", []) if len(body) > 1 else []
    return total, rows


@dataclass(frozen=True)
class TermPeriod:
    age: int
    start: date
    end: date


def term_periods() -> list[TermPeriod]:
    """제13대~제22대 임기. 규칙: 5월 30일 ~ 4년 뒤 5월 29일 (api_notes §1.6, 13대 1988-05-30 시작).

    nokivirranikoinnk 데이터에는 중복·오류가 있어(api_notes §1.6) 규칙값을 쓰고, 교차검증은 별도로 한다.
    """
    return [TermPeriod(age, date(1988 + 4 * (age - 13), 5, 30), date(1992 + 4 * (age - 13), 5, 29)) for age in range(13, 23)]


def ages_for_range(start: date | None, end: date | None) -> list[int]:
    out = []
    for t in term_periods():
        if (end is None or t.start <= end) and (start is None or t.end >= start):
            out.append(t.age)
    return out


class AssemblyClient:
    def __init__(self, http: HttpClient, api_key: str | None, daily_call_cap: int = 50000):
        self.http = http
        self.api_key = api_key
        self.daily_call_cap = daily_call_cap

    def _call(self, service: str, params: dict[str, Any], *, page: int = 1, page_size: int = 100,
              cache: bool = True, max_age_s: float | None = None) -> tuple[int, list[dict], Source]:
        if not self.api_key:
            raise AssemblyKeyError("NO-KEY", "국회 API 키(ASSEMBLY_API_KEY)가 없어 의안을 수집할 수 없습니다.")
        if self.http.calls_today(PROVIDER) >= self.daily_call_cap:
            raise AssemblyDailyLimit("LOCAL-CAP", f"오늘 호출 상한({self.daily_call_cap}회)에 도달했습니다. 내일 이어서 수집합니다.")
        q = {"KEY": self.api_key, "Type": "json", "pIndex": page, "pSize": page_size, **params}

        def ok(res: FetchResult) -> bool:
            try:
                parse_response(service, res.json())
                return True
            except Exception:
                return False

        res = self.http.fetch(PROVIDER, BASE + service, q, endpoint=service, cache=cache, max_age_s=max_age_s, cache_if=ok)
        if res.status_code != 200:
            raise AssemblyError(f"HTTP-{res.status_code}", res.text[:200])
        total, rows = parse_response(service, res.json())
        return total, rows, res.source

    def iter_rows(self, service: str, params: dict[str, Any], *, page_size: int = 1000,
                  max_age_s: float | None = None) -> Iterator[tuple[dict, Source]]:
        page = 1
        seen = 0
        while True:
            total, rows, src = self._call(service, params, page=page, page_size=page_size, max_age_s=max_age_s)
            for r in rows:
                yield r, src
            seen += len(rows)
            if not rows or seen >= total:
                return
            page += 1

    def total(self, service: str, params: dict[str, Any], max_age_s: float | None = 0) -> int:
        t, _, _ = self._call(service, params, page=1, page_size=1, cache=max_age_s != 0, max_age_s=max_age_s)
        return t

    # ---- 서비스별 ----
    def list_bills(self, age: int, *, max_age_s: float | None = None) -> Iterator[tuple[dict, Source]]:
        """TVBPMBILL11: 대수별 법률안 전체(의원·정부·위원장, 계류·처리)."""
        return self.iter_rows("TVBPMBILL11", {"AGE": str(age)}, max_age_s=max_age_s)

    def list_absorbed_bills(self, alt_bill_id: str, age: int) -> list[dict]:
        """대안(alt_bill_id)에 반영되어 폐기된 원안 목록 (TVBPMBILL11 BILL_ID_REF)."""
        return [r for r, _ in self.iter_rows("TVBPMBILL11", {"AGE": str(age), "BILL_ID_REF": alt_bill_id})]

    def get_summary(self, bill_no: str) -> tuple[str | None, Source | None]:
        """BPMBILLSUMMARY: 제안이유 및 주요내용 텍스트."""
        _, rows, src = self._call("BPMBILLSUMMARY", {"BILL_NO": bill_no})
        if not rows:
            return None, src
        return rows[0].get("SUMMARY"), src

    def get_detail(self, bill_id: str) -> tuple[dict | None, Source]:
        """BILLINFODETAIL: 공포일·공포번호 포함 상세."""
        _, rows, src = self._call("BILLINFODETAIL", {"BILL_ID": bill_id})
        return (rows[0] if rows else None), src

    def get_proposers(self, bill_id: str) -> tuple[list[dict], Source]:
        """BILLINFOPPSR: 제안자 명단(대표발의·발의자·찬성자)."""
        _, rows, src = self._call("BILLINFOPPSR", {"BILL_ID": bill_id}, page_size=1000)
        return rows, src

    def get_files(self, bill_id: str) -> tuple[dict | None, Source]:
        """BILLRCPV2: 의안원문·비용추계서 URL. 파일 자체는 내려받지 않는다(likms robots.txt)."""
        _, rows, src = self._call("BILLRCPV2", {"BILL_ID": bill_id})
        return (rows[0] if rows else None), src

    def list_subcommittee(self, age: int) -> Iterator[tuple[dict, Source]]:
        """TVBPMCONFINFO: 소위 심사정보(17대 이후)."""
        return self.iter_rows("TVBPMCONFINFO", {"AGE": str(age)})

    def list_member_bills(self, age: int) -> Iterator[tuple[dict, Source]]:
        """nzmimeepazxkubdpn: 의원발의 법률안(공동발의자 이름 PUBL_PROPOSER)."""
        return self.iter_rows("nzmimeepazxkubdpn", {"AGE": str(age)})

    def term_table(self) -> list[dict]:
        """nokivirranikoinnk: 역대 국회 임기(교차검증용, 중복·오류 있음)."""
        return [r for r, _ in self.iter_rows("nokivirranikoinnk", {})]


def count_co_proposers(proposer_rows: list[dict]) -> int | None:
    """공동발의자 수 = PPSR_ROLE='발의자' 행 수 − 1 (대표발의자 제외). 행이 없으면 None."""
    movers = [r for r in proposer_rows if r.get("PPSR_ROLE") == "발의자"]
    if not movers:
        return None
    return len(movers) - 1
