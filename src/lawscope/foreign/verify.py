"""번역문의 숫자·조문 번호가 원문과 같은지 코드로 검사한다 (PROMPT §6.3).

원문 숫자: 아라비아 숫자(13, 52-4의 52·4, 3.5), 한자 숫자(三年 → 3, 百五十 → 150), 영어 수 단어(one~twenty, thirty …).
번역문(한국어)은 아라비아 숫자로 쓰도록 지시하므로 아라비아 숫자와 한자어 수(삼, 오 등은 오탐이 많아 보지 않음)만 읽는다.
원문에 있는데 번역에 없거나, 번역에 있는데 원문에 없는 숫자를 경고로 돌려준다.
"""

from __future__ import annotations

import re
from collections import Counter

_DIGITS = re.compile(r"(?<![A-Za-z0-9.])\d+(?:[.,]\d+)*")  # 한글 바로 뒤 숫자(제5조)는 읽고, L52 같은 영문 접두 번호는 원문·번역 모두 같이 건너뜀
_KANJI_NUM = re.compile(r"[〇一二三四五六七八九十百千万]+")
_K = {"〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KU = {"十": 10, "百": 100, "千": 1000}
_EN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
       "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
       "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
       "hundred": 100}
_EN_RE = re.compile(r"\b(" + "|".join(_EN) + r")\b", re.I)
_DE = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11,
       "zwölf": 12, "zwanzig": 20, "dreißig": 30, "hundert": 100}
_FR = {"deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11,
       "douze": 12, "quinze": 15, "vingt": 20, "trente": 30, "cent": 100}
_WORDS = {"en": _EN, "de": _DE, "fr": _FR}
_FULLWIDTH = str.maketrans("０１２３４５６７８９", "0123456789")


def kanji_to_int(s: str) -> int | None:
    if "万" in s:
        head, _, tail = s.partition("万")
        h = kanji_to_int(head) if head else 1
        t = kanji_to_int(tail) if tail else 0
        return None if h is None or t is None else h * 10000 + t
    total, cur = 0, 0
    for ch in s:
        if ch in _K:
            cur = cur * 10 + _K[ch] if cur and s.find("十") < 0 and s.find("百") < 0 and s.find("千") < 0 else _K[ch]
        elif ch in _KU:
            total += (cur or 1) * _KU[ch]
            cur = 0
        else:
            return None
    return total + cur


def _norm(n: str) -> str:
    n = n.replace(",", "")
    if re.fullmatch(r"\d+\.0+", n):
        n = n.split(".")[0]
    return n.lstrip("0") or "0"


_SPACE_THOUSANDS = re.compile(r"(?<!\d)(\d{1,3})((?:[   ]\d{3})+)(?!\d)")
_DOT_THOUSANDS = re.compile(r"(?<![\d.])(\d{1,3})((?:\.\d{3})+)(?![\d.])")


def numbers(text: str, *, kanji: bool = False, english: bool = False, dot_thousands: bool = False,
            words: dict[str, int] | None = None) -> Counter:
    t = (text or "").translate(_FULLWIDTH)
    # 천 단위 구분: 프랑스 '1 000', 독일 '1.000' → 1000
    t = _SPACE_THOUSANDS.sub(lambda m: m.group(1) + re.sub(r"\D", "", m.group(2)), t)
    if dot_thousands:
        t = _DOT_THOUSANDS.sub(lambda m: m.group(1) + m.group(2).replace(".", ""), t)
    c: Counter = Counter(_norm(m) for m in _DIGITS.findall(t))
    if kanji:
        for m in _KANJI_NUM.findall(t):
            v = kanji_to_int(m)
            if v is not None:
                c[str(v)] += 1
    if english:
        words = {**_EN, **(words or {})}
    if words:
        for m in re.findall(r"\b(" + "|".join(words) + r")\b", t, re.I):
            c[str(words[m.lower()])] += 1
    return c


def check(original: str, translation: str, lang: str) -> list[str]:
    """경고 문구 목록(없으면 빈 목록)."""
    src = set(numbers(original, kanji=lang == "ja", dot_thousands=lang in ("de", "fr"), words=_WORDS.get(lang)))
    dst = set(numbers(translation))
    # 개수는 비교하지 않는다(번역이 '같은 항'을 반복해 쓰는 일이 잦아 오탐이 많음). 어떤 숫자가 있고 없는지만 본다.
    missing = sorted(src - dst, key=lambda x: (len(x), x))
    extra = sorted(dst - src, key=lambda x: (len(x), x))
    out = []
    if missing:
        out.append("⚠ 원문의 숫자가 번역에 없음: " + ", ".join(dict.fromkeys(missing)))
    if extra:
        out.append("⚠ 번역에 원문에 없는 숫자: " + ", ".join(dict.fromkeys(extra)))
    return out
