"""회차별 변경 내용 설명 (PLAN §10-9).

LLM은 신구 조문 diff와 가결 의안의 제안이유만 근거로 2~4문장을 쓴다. 번호·날짜는 설명에 넣지 않고
표의 원천 값을 쓴다. 설명 옆에는 원문 근거(조문 변경 부분, 제안이유 문장)를 그대로 붙인다.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from ..core.llm_client import BudgetExceeded, LLMError, LLMUnavailable, NoticeNotAcknowledged, sdk_error_note
from ..core.models import Field, Status
from ..core.tokenize_ko import split_sentences, tokenize
from .diff import changed_parts
from .match import bill_summary_text

SYSTEM = (
    "당신은 한국 법률의 개정 내용을 설명하는 도우미다. 주어진 '신구 조문 변경'과 '가결 의안의 제안이유'만 근거로 "
    "이번 개정에서 이 조문들이 무엇을 어떻게, 왜 바꾸었는지 한국어 2~4문장으로 설명한다. "
    "숫자·날짜·조 번호·공포번호는 쓰지 않는다. 근거에 없는 내용은 쓰지 않는다. 설명문만 출력한다."
)
PROMPT_HASH = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()[:12]
MAX_DIFF_CHARS = 3500
MAX_REASON_CHARS = 3000


def _evidence_sentences(reason: str, changes, k: int = 2) -> list[str]:
    """제안이유 문장 중 이번 변경(추가·삭제된 글자)과 어휘가 가장 많이 겹치는 문장을 원문 그대로 고른다."""
    words: set[str] = set()
    for c in changes:
        dels, ins = changed_parts(c.segments)
        for t in dels + ins:
            words |= set(tokenize(t))
    if not words:
        return []
    scored = []
    for s in split_sentences(reason):
        toks = set(tokenize(s))
        if toks:
            scored.append((len(words & toks) / (len(toks) ** 0.5), s))
    scored.sort(key=lambda x: -x[0])
    return [s for sc, s in scored[:k] if sc > 0]


def explain_entry(app, res, e) -> None:
    diff_txt = "\n".join(f"- {c.label()} [{c.change_type}]: {c.diff_text(60)}" for c in e.changes)[:MAX_DIFF_CHARS]
    reason = ""
    if e.match.status == Status.OK and e.match.bills:
        reason = bill_summary_text(app.db, e.match.bills[0].bill_no) or ""
    e.evidence = [f"{c.label()}: {c.diff_text(25)}" for c in e.changes[:2]]
    if reason:
        e.evidence += _evidence_sentences(reason, e.changes)
    repl = "\n".join(f"- '{x}' → '{y}' ({n}곳)" for x, y, n in e.replacements)
    key = hashlib.sha256(f"{PROMPT_HASH}|{e.version.mst}|{diff_txt}|{repl}|{reason[:200]}".encode("utf-8")).hexdigest()
    hit = app.db.execute("SELECT text FROM history_llm WHERE cache_key=?", (key,)).fetchone()
    if hit:
        e.explanation = Field.ok(hit[0])
        return
    user = f"[법령] {e.version.law_name} ({e.version.rev_kind})\n"
    if repl:
        user += f"[바뀐 표현(어절 단위 집계)]\n{repl}\n"
    user += f"[신구 조문 변경] ([-삭제-] {{+추가+}})\n{diff_txt}\n"
    user += f"[가결 의안의 제안이유]\n{reason[:MAX_REASON_CHARS]}" if reason else "[가결 의안의 제안이유] 없음(의안 미연결)"
    try:
        r = app.llm.complete("explain", SYSTEM, user, max_tokens=1200, expected_output_tokens=300)
    except LLMUnavailable:
        e.explanation = Field.missing(note="LLM 키 없음")
        return
    except NoticeNotAcknowledged:
        e.explanation = Field.missing(note="LLM 전송 고지 미확인 — 설정에서 확인")
        return
    except BudgetExceeded:
        e.explanation = Field.missing(note="월 예산 초과")
        return
    except LLMError as ex:
        e.explanation = Field(value=None, status=Status.ERROR, note=f"설명 실패: {ex}")
        return
    except Exception as ex:
        e.explanation = Field(value=None, status=Status.ERROR, note=sdk_error_note("설명", ex))
        return
    text = r.text.strip()
    bad = re.findall(r"제\s*\d+\s*(?:조|호)", text)
    with app.llm_lock:
        app.db.execute("INSERT OR REPLACE INTO history_llm(cache_key, provider, model, text, created_at) VALUES(?,?,?,?,?)",
                       (key, r.provider, r.model, text, datetime.now().isoformat(timespec="seconds")))
        app.db.commit()
    e.explanation = Field(value=text, status=Status.OK,
                          note=f"⚠ 설명에 조·호 번호가 들어감: {', '.join(bad)} — 표의 원천 값을 확인하세요" if bad else None)
