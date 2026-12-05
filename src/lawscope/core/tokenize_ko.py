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
    """원문을 문장으로 나눈다. 반환 문장은 원문의 부분 문자열이다(공백 정리 외 변형 없음)."""
    if not text:
        return []
    out: list[str] = []
    for block in _LINE_SPLIT.split(text):
        block = block.strip()
        if not block:
            continue
        for line in block.split("\n"):
            line = line.strip()
            if line:
                out.extend(_split_block(line))
    return out
