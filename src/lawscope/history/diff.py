"""조문 비교: 글자 단위 diff와 유사도 (PLAN §10-4, 5).

diff는 정규화한 조문(연혁 주석·공백 제거) 사이에서 구한다. 표시용 마크업은 원문 글자를 그대로 쓴다.
"""

from __future__ import annotations

import html
import re
from difflib import SequenceMatcher

from ..core.models import DiffSegment

_WS = re.compile(r"\s+")


def char_diff(old: str | None, new: str | None) -> list[DiffSegment]:
    """글자 단위 diff. 변경 사이에 낀 한 글자짜리 같음 구간은 변경에 합쳐 잘게 쪼개지지 않게 한다."""
    old, new = old or "", new or ""
    ops = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    out: list[DiffSegment] = []
    pend_del, pend_ins = [], []

    def push(op: str, text: str) -> None:
        if not text:
            return
        if out and out[-1].op == op:
            out[-1] = DiffSegment(op=op, text=out[-1].text + text)
        else:
            out.append(DiffSegment(op=op, text=text))

    def flush() -> None:
        push("delete", "".join(pend_del))
        push("insert", "".join(pend_ins))
        pend_del.clear()
        pend_ins.clear()

    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            t = old[i1:i2]
            if len(t) <= 1 and (pend_del or pend_ins) and k < len(ops) - 1:
                pend_del.append(t)
                pend_ins.append(t)
                continue
            flush()
            push("equal", t)
        else:
            pend_del.append(old[i1:i2])
            pend_ins.append(new[j1:j2])
    flush()
    return out


def changed_parts(segs: list[DiffSegment]) -> tuple[list[str], list[str]]:
    return [s.text for s in segs if s.op == "delete"], [s.text for s in segs if s.op == "insert"]


def render_text(segs: list[DiffSegment], context: int | None = 40) -> str:
    """[-삭제-]{+추가+} 표기. context가 있으면 변경 없는 긴 구간은 앞뒤만 남기고 줄인다."""
    out = []
    for i, s in enumerate(segs):
        if s.op == "equal":
            t = s.text
            if context is not None and len(t) > 2 * context + 5:
                head = t[:context] if i > 0 else ""
                tail = t[-context:] if i < len(segs) - 1 else ""
                t = (head + " … " + tail).strip() if (head or tail) else " … "
            out.append(t)
        elif s.op == "delete":
            out.append(f"[-{s.text}-]")
        else:
            out.append(f"{{+{s.text}+}}")
    return "".join(out)


def render_html(segs: list[DiffSegment], context: int | None = 80) -> str:
    """<del>/<ins> 표기. context가 있으면 변경 없는 긴 구간은 앞뒤만 남긴다."""
    out = []
    for i, s in enumerate(segs):
        t = s.text
        if s.op == "equal" and context is not None and len(t) > 2 * context + 5:
            head = t[:context] if i > 0 else ""
            tail = t[-context:] if i < len(segs) - 1 else ""
            out.append(html.escape(head) + " <span class='meta'>…</span> " + html.escape(tail))
            continue
        t = html.escape(t).replace("\n", "<br>")
        if s.op == "equal":
            out.append(t)
        elif s.op == "delete":
            out.append(f"<del>{t}</del>")
        else:
            out.append(f"<ins>{t}</ins>")
    return "".join(out)


def _grams(text: str, n: int = 3) -> set[str]:
    t = _WS.sub("", text or "")
    if len(t) < n:
        return {t} if t else set()
    return {t[i:i + n] for i in range(len(t) - n + 1)}


def similarity(a: str, b: str) -> float:
    """문자 3-gram 자카드 유사도 (0~1)."""
    ga, gb = _grams(a), _grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def containment(part: str, whole: str) -> float:
    """part의 3-gram 중 whole에 들어 있는 비율 (분리·통합 후보 판정용)."""
    gp, gw = _grams(part), _grams(whole)
    if not gp:
        return 0.0
    return len(gp & gw) / len(gp)


def squash(text: str) -> str:
    """키워드 비교용: 공백과 가운뎃점 변형(ㆍ/·)을 맞춘다."""
    return _WS.sub("", (text or "").replace("ㆍ", "·"))
