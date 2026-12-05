"""한국어 토큰화·문장 분리 (Kiwi).

BM25용 토큰: 체언·용언 어간·어근·외국어·한자·숫자만 남기고 조사·어미는 버린다.
"""

from __future__ import annotations

import re
import threading
from functools import lru_cache
from pathlib import Path

_KEEP_PREFIX = ("NN", "NR", "NP", "VV", "VA", "XR", "SL", "SH", "SN", "MAG")
_DROP_TAGS = {"NNB"}  # 의존명사(것, 수 등)
_lock = threading.Lock()
_kiwi = None

USER_DICT = Path(__file__).resolve().parent.parent / "data" / "legal_terms.txt"
HANJA_MAP = Path(__file__).resolve().parent.parent / "data" / "hanja_hangul.tsv"

# ---- 한자 → 한글 (검색 토큰·임베딩 입력 전용. 표시·근거 문장은 원문 유지) ----
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_Y_VOWELS = {2, 6, 7, 12, 17, 20}  # ㅑ ㅕ ㅖ ㅛ ㅠ ㅣ (중성 인덱스)
_hanja: dict[str, str] | None = None


def _hanja_map() -> dict[str, str]:
    global _hanja
    if _hanja is None:
        m: dict[str, str] = {}
        if HANJA_MAP.exists():
            for line in HANJA_MAP.read_text(encoding="utf-8").splitlines():
                if line and not line.startswith("#") and "\t" in line:
                    k, v = line.split("\t", 1)
                    m[k] = v
        _hanja = m
    return _hanja


def _decompose(syl: str) -> tuple[int, int, int] | None:
    code = ord(syl) - 0xAC00
    if not 0 <= code < 11172:
        return None
    return code // 588, (code % 588) // 28, code % 28


def _compose(c: int, v: int, t: int) -> str:
    return chr(0xAC00 + c * 588 + v * 28 + t)


def _initial_rule(syl: str) -> str:
    """두음법칙: 단어 첫머리 ㄹ→ㅇ/ㄴ, ㄴ→ㅇ (ㅣ계 모음 앞)."""
    d = _decompose(syl)
    if not d:
        return syl
    c, v, t = d
    if c == 5:  # ㄹ
        return _compose(11 if v in _Y_VOWELS else 2, v, t)
    if c == 2 and v in _Y_VOWELS:  # ㄴ
        return _compose(11, v, t)
    return syl


# 읽는 법이 낱말마다 다른 한자: 기본 독음을 바꾸고, 예외 낱말은 통째로 바꾼다.
_CHAR_OVERRIDES = {"更": "경"}
_WORD_OVERRIDES = {"不利益": "불이익", "更新": "갱신", "更生": "갱생", "音樂": "음악", "娛樂": "오락", "快樂": "쾌락"}


def hanja_to_hangul(text: str) -> str:
    m = _hanja_map()
    if not m or not text:
        return text
    for w, r in _WORD_OVERRIDES.items():
        if w in text:
            text = text.replace(w, r)
    out: list[str] = []
    prev_hanja = False
    for ch in text:
        h = _CHAR_OVERRIDES.get(ch) or m.get(ch)
        if h is None:
            out.append(ch)
            prev_hanja = False
            continue
        if prev_hanja and out and out[-1] == "불":
            d = _decompose(h)
            if d and d[0] in (3, 12):  # 不 다음 ㄷ·ㅈ → 부 (부당, 부정)
                out[-1] = "부"
        if not prev_hanja:
            h = _initial_rule(h)
        elif h in ("렬", "률") and out:
            d = _decompose(out[-1][-1])
            if d and (d[2] == 0 or d[2] == 4):  # 앞 음절이 모음 또는 ㄴ 받침
                h = "열" if h == "렬" else "율"
        out.append(h)
        prev_hanja = True
    return "".join(out)


def _get_kiwi():
    global _kiwi
    with _lock:
        if _kiwi is None:
            from kiwipiepy import Kiwi

            kiwi = Kiwi()
            if USER_DICT.exists():
                for line in USER_DICT.read_text(encoding="utf-8").splitlines():
                    word = line.strip()
                    if word and not word.startswith("#"):
                        kiwi.add_user_word(word, "NNP")
            _kiwi = kiwi
        return _kiwi


def tokenize(text: str) -> list[str]:
    if not text:
        return []
    kiwi = _get_kiwi()
    out: list[str] = []
    text = hanja_to_hangul(text)
    with _lock:
        tokens = kiwi.tokenize(text)
    for t in tokens:
        tag = t.tag.split("-")[0]  # VV-R 등 접미 제거
        if tag in _DROP_TAGS or not tag.startswith(_KEEP_PREFIX):
            continue
        form = t.form.lower()
        if tag in ("VV", "VA"):
            form += "다"
        out.append(form)
    return out


def tokens_for_index(text: str) -> str:
    return " ".join(tokenize(text))


_FTS_SPECIAL = re.compile(r'["*^():\-]')


def fts_query(text: str) -> str:
    """질의를 FTS5 MATCH 식으로: 토큰들을 OR로 묶는다(BM25가 순위를 매김)."""
    toks = [_FTS_SPECIAL.sub(" ", t).strip() for t in tokenize(text)]
    toks = [t for t in dict.fromkeys(toks) if t]
    return " OR ".join(f'"{t}"' for t in toks)


_LINE_SPLIT = re.compile(r"\n\s*\n|\n(?=\s*(?:■|□|○|●|◇|가\.|나\.|다\.|\d+\.|[①-⑳]))")


@lru_cache(maxsize=2048)
def _split_block(block: str) -> tuple[str, ...]:
    kiwi = _get_kiwi()
    with _lock:
        sents = kiwi.split_into_sents(block)
    return tuple(s.text.strip() for s in sents if s.text.strip())


def split_sentences(text: str) -> list[str]:
    """원문을 문장으로 나눈다.

    문단(빈 줄·항목 기호로 구분) 안의 줄바꿈은 공백으로 이어 붙인 뒤 나눈다(원문에 문장 중간 줄바꿈이 많음).
    따라서 반환 문장은 '공백만 정리된' 원문 부분 문자열이다. 글자는 바꾸지 않는다.
    """
    if not text:
        return []
    out: list[str] = []
    for block in _LINE_SPLIT.split(text):
        block = re.sub(r"\s+", " ", block).strip()
        if block:
            out.extend(_split_block(block))
    return out


def squash_ws(text: str) -> str:
    """근거 문장 대조용: 공백 정리."""
    return re.sub(r"\s+", " ", text or "").strip()
