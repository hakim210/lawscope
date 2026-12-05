"""의안 요약(LLM): 질의와 무관하게 생성해 캐시한다(B2). 원문 근거 문장과 함께 표시한다.

정확성 원칙(PROMPT §3.4, §4.2): 요약에 원문에 없는 숫자가 있으면 코드로 찾아 경고를 붙인다.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from ..core.llm_client import BudgetExceeded, LLMError, LLMUnavailable, NoticeNotAcknowledged, sdk_error_note
from ..core.models import Field, Status

SYSTEM = (
    "당신은 국회 법률안의 '제안이유 및 주요내용'을 요약하는 도우미다. "
    "주어진 원문만 근거로 한국어 2~3문장으로 요약한다. 무엇을 어떻게 바꾸려는지 중심으로 쓴다. "
    "원문에 없는 사실·숫자·날짜·조문 번호·법률명을 넣지 않는다. 요약문만 출력한다."
)
PROMPT_HASH = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()[:12]
MAX_INPUT_CHARS = 6000

_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def numbers_not_in_source(summary: str, source: str) -> list[str]:
    src_nums = set(n.replace(",", "") for n in _NUM.findall(source))
    out = []
    for n in _NUM.findall(summary):
        if n.replace(",", "") not in src_nums:
            out.append(n)
    return out


def cached(conn, bill_no: str) -> str | None:
    row = conn.execute("SELECT summary FROM bill_llm_summary WHERE bill_no=? AND prompt_hash=?",
                       (bill_no, PROMPT_HASH)).fetchone()
    return row[0] if row else None


def summarize(app, bill_no: str, source_text: str | None) -> Field[str]:
    if not source_text:
        return Field.missing(note="제안이유 원문 없음")
    hit = cached(app.db, bill_no)
    if hit is not None:
        return _with_check(hit, source_text)
    text = source_text[:MAX_INPUT_CHARS]
    try:
        r = app.llm.complete("summary", SYSTEM, text, max_tokens=1200, expected_output_tokens=300)
    except LLMUnavailable:
        return Field.missing(note="LLM 키 없음")
    except NoticeNotAcknowledged:
        return Field.missing(note="LLM 전송 고지 미확인 — 설정에서 확인")
    except BudgetExceeded:
        return Field.missing(note="월 예산 초과")
    except LLMError as e:
        return Field(value=None, status=Status.ERROR, note=f"요약 실패: {e}")
    except Exception as e:  # 공급사 SDK 오류(429 등)
        return Field(value=None, status=Status.ERROR, note=sdk_error_note("요약", e))
    summary = r.text.strip()
    with app.llm_lock:
        app.db.execute(
            "INSERT OR REPLACE INTO bill_llm_summary(bill_no, provider, model, summary, created_at, prompt_hash) VALUES(?,?,?,?,?,?)",
            (bill_no, r.provider, r.model, summary, datetime.now().isoformat(timespec="seconds"), PROMPT_HASH))
        app.db.commit()
    return _with_check(summary, source_text)


def _with_check(summary: str, source: str) -> Field[str]:
    bad = numbers_not_in_source(summary, source)
    if bad:
        return Field(value=summary, status=Status.OK, note=f"⚠ 원문에 없는 숫자: {', '.join(bad)}")
    return Field.ok(summary)
