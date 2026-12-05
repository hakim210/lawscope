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
# 서수(eighth day → 8일째)
_EN.update({"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
            "tenth": 10, "eleventh": 11, "twelfth": 12, "fifteenth": 15, "twentieth": 20, "thirtieth": 30})
_DE.update({"ersten": 1, "erste": 1, "zweiten": 2, "zweite": 2, "dritten": 3, "dritte": 3, "vierten": 4, "fünften": 5,
            "sechsten": 6, "siebten": 7, "achten": 8, "neunten": 9, "zehnten": 10})
_FR.update({"premier": 1, "première": 1, "deuxième": 2, "second": 2, "troisième": 3, "quatrième": 4, "cinquième": 5,
            "sixième": 6, "septième": 7, "huitième": 8, "neuvième": 9, "dixième": 10, "quinzième": 15, "trentième": 30})
_WORDS = {"en": _EN, "de": _DE, "fr": _FR}
SMALL_WORD_MAX = 10  # 원문이 낱말·한자로 쓴 10 이하의 수는 번역에 숫자로 없어도 경고하지 않는다(예: 一の投票区 → 하나의 투표구)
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
    """경고 문구 목록(없으면 빈 목록).

    - 원문에 아라비아 숫자로 쓴 수와 낱말·한자로 쓴 11 이상의 수는 번역에 있어야 한다(없으면 누락·오역 의심).
    - 원문이 낱말·한자로 쓴 10 이하의 수(一, two, eighth …)는 번역이 '하나의'처럼 글로 옮길 수 있어 요구하지 않는다.
    - 번역에 있는 수는 원문에 (숫자든 낱말이든) 있어야 한다(없으면 오역 의심).
    """
    dot = lang in ("de", "fr")
    digits = set(numbers(original, dot_thousands=dot))
    with_words = set(numbers(original, kanji=lang == "ja", dot_thousands=dot, words=_WORDS.get(lang)))
    word_only = with_words - digits
    required = digits | {n for n in word_only if not n.isdigit() or int(n) > SMALL_WORD_MAX}
    dst = set(numbers(translation))
    missing = sorted(required - dst, key=lambda x: (len(x), x))
    extra = sorted(dst - with_words, key=lambda x: (len(x), x))
    out = []
    if missing:
        out.append("⚠ 숫자 대조: 원문의 " + ", ".join(dict.fromkeys(missing)) + "이(가) 번역에 보이지 않습니다 — 번역 누락·오역인지 원문과 비교해 보세요")
    if extra:
        out.append("⚠ 숫자 대조: 번역의 " + ", ".join(dict.fromkeys(extra)) + "이(가) 원문에 없습니다 — 오역인지 원문과 비교해 보세요")
    return out
