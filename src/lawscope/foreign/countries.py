"""M3 대상 국가 설정 (PROMPT §6.2, PLAN_M3 v0.2).

prefixes: global-law 검색 범위(국가 법률 + 헌법). 주법·하위법령·의회 자료·관보 원본은 넣지 않는다.
level: 결과에 표시하는 대상 수준.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Country:
    code: str
    name_ko: str
    lang: str  # 검색어 언어
    lang_name: str
    prefixes: tuple[str, ...]
    level: str
    tier: int  # 0 기본, 1 = 1순위 추가(유사 사례가 있을 때)
    extra_sources: tuple[str, ...] = field(default_factory=tuple)  # global-law 밖 소스


COUNTRIES: dict[str, Country] = {c.code: c for c in [
    Country("us", "미국", "en", "English", ("united-states/federal/usc",),
            "연방법(U.S. Code) + 연방헌법. 주법 제외", 0, ("us-constitution",)),
    Country("uk", "영국", "en", "English", ("united-kingdom/uk/legislation/ukpga",),
            "UK Public General Acts(영국 의회 법률). 성문 헌법 없음. 스코틀랜드·웨일스·북아일랜드 의회 법률 제외", 0),
    Country("de", "독일", "de", "German", ("germany/bund/acts/bund/gesetze", "germany/bund/acts/grundgesetz"),
            "연방법 + 기본법(Grundgesetz). 주법 제외", 0),
    Country("fr", "프랑스", "fr", "French", ("france/national/acts/codes", "france/national/acts/constitution"),
            "법전(Codes) + 1958년 헌법. 법전에 편입되지 않은 개별 법률·명령 제외", 0),
    Country("jp", "일본", "ja", "Japanese", ("japan/national/acts/act", "japan/national/acts/constitution"),
            "법률(法律) + 일본국헌법. 정령·성령 제외", 0),
    Country("eu", "EU", "en", "English", ("european-union/union/acts",), "EU 규정·지침·조약", 1),
    Country("ca", "캐나다", "en", "English", ("canada/federal/acts",), "연방법. 주법 제외(헌법 미포함)", 1),
    Country("au", "호주", "en", "English", ("australia/federal/acts",), "연방법(Commonwealth) + 연방헌법. 주법 제외", 1),
    Country("nz", "뉴질랜드", "en", "English", ("new-zealand/national/acts",), "법률(Acts)", 1),
]}
DEFAULT = ("us", "uk", "de", "fr", "jp")
TIER1 = ("eu", "ca", "au", "nz")
# 2순위: EU 회원국 (목록만 제시. global-law에 있으나 이번 단계에서는 처리하지 않음)
TIER2_NAMES = ["오스트리아", "벨기에", "불가리아", "크로아티아", "키프로스", "체코", "덴마크", "에스토니아", "핀란드", "그리스", "헝가리",
               "아일랜드", "이탈리아", "라트비아", "리투아니아", "룩셈부르크", "몰타", "네덜란드", "폴란드", "포르투갈", "루마니아",
               "슬로바키아", "슬로베니아", "스페인", "스웨덴"]


# ---- 조문 번호 표시 (원문 데이터의 제목·경로에서만 읽는다) ----
_HEAD_PATTERNS = [
    re.compile(r"^(\d+\s+U\.S\.C\.\s+§\s*[\w.-]+)"),  # 52 U.S.C. § 30106
    re.compile(r"^(§+\s*\d+[a-z]*)"),  # § 9, § 9a
    re.compile(r"^(Art(?:ikel|icle|\.)\s*[\w.-]+)", re.I),  # Art. 21 / Article 3 / Artikel 5
    re.compile(r"^(Sch\.?\s*\d*\s*para(?:graph)?\.?\s*\w+)", re.I),  # Sch. 1 para. 3
    re.compile(r"^(第[一二三四五六七八九十百千〇\d]+条(?:の[一二三四五六七八九十百千〇\d]+)*)"),  # 第五条の二
    re.compile(r"^((?:L|R|D|LO)?\.?\s?\d+[\w.-]*)\b"),  # L52-4 / 13 / 37A
]


def number_label(path: str, heading: str | None = None) -> tuple[str, bool]:
    """(표시 번호, 원문에서 읽었는지). 제목에서 못 읽으면 경로 끝에서 읽고, 그것도 안 되면 '번호 미확인'."""
    h = (heading or "").strip()
    for p in _HEAD_PATTERNS:
        m = p.match(h)
        if m:
            lab = m.group(1).strip()
            if re.fullmatch(r"\d+[A-Z]*", lab) and "/section/" in path:
                lab = f"s. {lab}"
            elif re.fullmatch(r"\d+[A-Za-z.]*", lab) and re.search(r"/(?:s|sec)-[\w.]+\.md$", path):
                lab = f"s. {lab}"
            return lab, True
    last = path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".md")
    parent = path.rstrip("/").rsplit("/", 2)[-2] if path.count("/") >= 2 else ""
    if last in ("text", "index") or not re.search(r"\d", last):
        return "번호 미확인", False
    m = re.search(r"/schedule/(\w+)?/?paragraph/(\w+)\.md$", path)
    if m:
        return (f"Sch. {m.group(1)} para. {m.group(2)}" if m.group(1) else f"Sch. para. {m.group(2)}"), True
    m = re.match(r"^(?:s|sec|section)-0*(\d+[\w.]*)$", last, re.I)
    if m:
        return f"s. {m.group(1)}", True
    m = re.match(r"^art-0*(\d+)((?:-\d+)*)$", last)
    if m and path.startswith("japan/"):
        return "第" + m.group(1) + "条" + "".join(f"の{x}" for x in m.group(2).split("-") if x), True
    m = re.match(r"^art-0*(\d+[\w-]*)$", last)
    if m:
        return f"Art. {m.group(1).replace('-', '')}", True
    if parent == "section":
        return f"s. {last}", True
    if parent == "artikel":
        return f"Art. {last.lstrip('0')}", True
    if re.match(r"^0*\d+[a-z]*$", last) and "/gesetze/" in path:
        return f"§ {last.lstrip('0')}", True
    if re.match(r"^[LRD]?O?\d", last) and path.startswith("france/"):
        return f"Article {last}", True
    if path.startswith("united-states/federal/usc/title-"):
        t = path.split("title-")[1].split("/")[0]
        return f"{t} U.S.C. § {last}", True
    return last, False
