"""질의 분해 (LLM, 용도 decompose): 하위 항목 + 나라별 그 나라 말 검색어 + 관련 법률 후보.

LLM이 낸 법률 후보는 그대로 쓰지 않는다. 검색 단계에서 global-law에 그 법령이 실제로 있는지 확인한 것만 쓴다.
결과는 llm_cache에 캐시한다(같은 질의·국가·하위 항목이면 다시 부르지 않음).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from .countries import COUNTRIES

SYSTEM = """You help a Korean legal researcher search foreign national legislation.
Given a research question in Korean, return ONLY a JSON object (no prose, no code fence) with:
{
 "subtopics": [{"id": "S1", "ko": "<short Korean label>"}, ...],          // 2-6 sub-questions; keep the user's own split if given
 "countries": {
   "<code>": {
     "anchors": ["<plain base term of concept 1>", "<plain base term of concept 2>", "<narrower term>", ...],                                   // 1-4 core terms exactly as that country's statutes write them: at least one for EACH distinct concept in the question, and always the plain base term of each concept as statutes define it (e.g. "artificial intelligence" AND "electioneering communication"); avoid generic words such as "Commissioner" alone
     "queries": {"S1": ["<keyword phrase>", "<keyword phrase>"], ...},    // 2-3 per subtopic, IN THE COUNTRY'S LANGUAGE
     "laws": [{"name": "<official title in that language>", "citation": "<official citation if known>"}]  // 0-3 most relevant statutes or the constitution
   }, ...
 }
}
Rules for queries: each is 1-2 words (at most 3) of statutory vocabulary that would literally appear on ONE line of the provision
(a full-text keyword search requires all words on the same line). Prefer the institution's official name in that country
(e.g. "Chief Electoral Officer", "Bundeswahlleiter", "中央選挙管理会"). Japanese queries must be a single word (no spaces).
If the function is shared by several bodies, or performed by temporary bodies set up only for elections, include each body's name in
"anchors" and its statute in "laws". The FIRST anchors must be the plain base terms of each concept exactly as statutes define them (e.g. "artificial intelligence",
not "deceptive AI"). For "laws" name, for EACH concept, the main statute that defines or regulates it (e.g. both an AI statute
and an election statute); for France name the Code (e.g. "Code électoral") or
"Constitution du 4 octobre 1958"; for the US constitution use "Constitution of the United States". Do not invent statutes.
For the UK give citations like "2000 c. 41"; for the US give "52 U.S.C. 30106" style citations when known."""

PROMPT_HASH = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()[:12]


@dataclass
class SubTopic:
    id: str
    ko: str


@dataclass
class CountryPlan:
    queries: dict[str, list[str]] = field(default_factory=dict)
    laws: list[dict] = field(default_factory=list)
    anchors: list[str] = field(default_factory=list)


@dataclass
class Plan:
    query: str
    subtopics: list[SubTopic]
    countries: dict[str, CountryPlan]
    source: str = "LLM"  # LLM | 사용자 수정

    def to_json(self) -> str:
        return json.dumps({"query": self.query, "subtopics": [s.__dict__ for s in self.subtopics],
                           "countries": {k: v.__dict__ for k, v in self.countries.items()}, "source": self.source},
                          ensure_ascii=False)

    @classmethod
    def from_json(cls, s: str) -> "Plan":
        d = json.loads(s)
        return cls(d["query"], [SubTopic(**x) for x in d["subtopics"]],
                   {k: CountryPlan(**v) for k, v in d["countries"].items()}, d.get("source", "LLM"))


class DecomposeError(RuntimeError):
    pass


def _extract_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        raise DecomposeError("LLM 응답에서 JSON을 찾지 못했습니다")
    return json.loads(t[i:j + 1])


def parse_plan(query: str, data: dict, codes: list[str], fixed: list[str] | None) -> Plan:
    subs = []
    for i, s in enumerate(data.get("subtopics") or [], 1):
        ko = str(s.get("ko") or "").strip() if isinstance(s, dict) else str(s).strip()
        sid = str(s.get("id") or f"S{i}") if isinstance(s, dict) else f"S{i}"
        if ko:
            subs.append(SubTopic(sid, ko))
    if fixed:  # 사용자가 정한 하위 항목이 우선
        subs = [SubTopic(f"S{i}", ko) for i, ko in enumerate(fixed, 1)]
    if not subs:
        raise DecomposeError("하위 항목이 비어 있습니다")
    ids = {s.id for s in subs}
    countries: dict[str, CountryPlan] = {}
    raw = data.get("countries") or {}
    for code in codes:
        c = raw.get(code) or {}
        q = {sid: [str(x).strip() for x in (c.get("queries") or {}).get(sid, []) if str(x).strip()][:3]
             for sid in ids}
        laws = [x for x in (c.get("laws") or []) if isinstance(x, dict) and x.get("name")][:3]
        anchors = [str(x).strip() for x in (c.get("anchors") or []) if str(x).strip()][:3]
        countries[code] = CountryPlan(q, laws, anchors)
    return Plan(query, subs, countries)


def decompose(app, query: str, codes: list[str], subtopics: list[str] | None = None) -> Plan:
    key = hashlib.sha256(json.dumps([PROMPT_HASH, query, sorted(codes), subtopics or []], ensure_ascii=False)
                         .encode("utf-8")).hexdigest()
    with app.db_lock:
        row = app.db.execute("SELECT text FROM llm_cache WHERE cache_key=?", (key,)).fetchone()
    if row:
        return Plan.from_json(row[0])
    langs = ", ".join(f"{c} ({COUNTRIES[c].name_ko}, write queries in {COUNTRIES[c].lang_name})" for c in codes)
    user = f"Research question (Korean): {query}\nCountry codes: {langs}\n"
    if subtopics:
        user += "Use exactly these subtopics, in this order, as S1..Sn: " + " | ".join(subtopics) + "\n"
    r = app.llm.complete("decompose", SYSTEM, user, max_tokens=4000, expected_output_tokens=1500)
    try:
        plan = parse_plan(query, _extract_json(r.text), codes, subtopics)
    except (ValueError, DecomposeError) as e:
        raise DecomposeError(f"질의 분해 결과를 읽지 못했습니다: {e}") from e
    if subtopics:
        plan.source = "사용자 수정"
    with app.llm_lock:
        app.db.execute("INSERT OR REPLACE INTO llm_cache(cache_key, purpose, provider, model, text, created_at) VALUES(?,?,?,?,?,?)",
                       (key, "decompose", r.provider, r.model, plan.to_json(), datetime.now().isoformat(timespec="seconds")))
        app.db.commit()
    return plan
