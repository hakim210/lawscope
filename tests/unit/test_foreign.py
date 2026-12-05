"""M3 해외 법령: 네트워크·LLM 없이 가짜 global-law와 가짜 LLM으로 검증."""

import json

import httpx
import pytest

from lawscope.collectors.foreign.globallaw import (ActHit, GlobalLawClient, GlobalLawError, Provision, SearchResult,
                                                   split_read_text, strip_front_matter)
from lawscope.collectors.foreign.us_constitution import parse_pages
from lawscope.core.app import App
from lawscope.core.config import load_config
from lawscope.core.llm_client import ProviderReply
from lawscope.foreign.countries import number_label
from lawscope.foreign.decompose import Plan, parse_plan
from lawscope.foreign.verify import check, kanji_to_int


# ---------- 번호·숫자 ----------
@pytest.mark.parametrize("path,heading,label", [
    ("germany/bund/acts/bund/gesetze/bwahlg/0008.md", "§ 8 Gliederung der Wahlorgane", "§ 8"),
    ("germany/bund/acts/bund/gesetze/bwahlg/0008a.md", None, "§ 8a"),
    ("japan/national/acts/act/1950/100/art-005-2.md", None, "第5条の2"),
    ("canada/federal/acts/E-2.01/s-013.md", None, "s. 13"),
    ("france/national/acts/codes/code-electoral/L113-1.md", None, "Article L113-1"),
    ("united-kingdom/uk/legislation/ukpga/2000/41/section/3.md", "3 Appointment of Electoral Commissioners", "s. 3"),
    ("united-kingdom/uk/legislation/ukpga/2000/41/schedule/1/paragraph/3.md", None, "Sch. 1 para. 3"),
    ("united-states/federal/usc/title-52/30106.md", None, "52 U.S.C. § 30106"),
    ("germany/bund/acts/grundgesetz/artikel/021.md", None, "Art. 21"),
])
def test_number_label(path, heading, label):
    assert number_label(path, heading) == (label, True)


def test_number_label_unknown():
    assert number_label("canada/federal/acts/F-11/text.md") == ("번호 미확인", False)


def test_verify_numbers():
    assert kanji_to_int("百五十") == 150 and kanji_to_int("二千二十六") == 2026
    assert check("９　委員の任期は、三年とする。第五条の二", "9. 위원의 임기는 3년으로 한다. 제5조의2", "ja") == []
    assert check("Der Ausschuss besteht aus acht Beisitzern (2)", "(2) 위원회는 8명", "de") == []
    assert check("bis zu 10.000 Euro, § 3", "최대 10,000유로, 제3조", "de") == []
    assert check("Article L52-4 : 1 000 euros", "제L52-4조: 1,000유로", "fr") == []
    w = check("§ 9 Absatz 3 gilt", "제9조 제4항이 적용", "de")
    assert any("3" in x for x in w) and any("4" in x for x in w)


# ---------- 응답 파싱 ----------
def test_split_read_text_and_front_matter():
    text = ("=== a/s-1.md (Last changed by X, in force 2026-01-01) ===\n---\ntitle: Act, s. 1\nheading: 1 Short title.\n---\n"
            "(1) Body one.\n\n=== a/s-2.md (Last changed by X) ===\n2 (1) Body two.")
    parts = split_read_text(text)
    assert parts["a/s-1.md"].startswith("# 1 Short title.") and "title:" not in parts["a/s-1.md"]
    assert parts["a/s-2.md"] == "2 (1) Body two."
    assert strip_front_matter("no front") == "no front"


def test_us_constitution_parser():
    page = ("<h2>Main menu</h2><h2 id='1'>Article. I.</h2><h3>Section. 1.</h3><p>All legislative Powers…</p>"
            "<h3>Section. 2.</h3><p>The House…</p><p>No Person shall…</p><h2>On This Page</h2><p>junk</p>")
    page2 = "<h3>Amendment I</h3><p>Congress shall make no law…</p><h2>Founding Documents</h2>"
    ps = parse_pages([page, page2])
    assert [p.text.split("\n")[0] for p in ps] == ["Art. I, § 1", "Art. I, § 2", "Amend. I"]
    assert "No Person" in ps[1].text and "junk" not in ps[1].text


# ---------- global-law 클라이언트 (가짜 서버) ----------
def _mcp_transport(calls, rate_limit_once=False):
    state = {"limited": not rate_limit_once}

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        calls.append(body["method"])
        if body["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18"}})
        if not state["limited"]:
            state["limited"] = True
            return httpx.Response(429, text="rate limit: retry in 2 s")
        name = body["params"]["name"]
        sc = {"search_law": {"results": [{"path": "japan/national/acts/act/1950/100/art-005-2.md", "line": 1, "text": "（中央選挙管理会）"}],
                             "acts": [], "caveats": ["japan: record runs to 2026-11-02"]},
              "read_law": {"provisions": [{"path": "p/a.md", "last_change": {"law": "L", "in_force": "2026-09-03"}}],
                           "text": "=== p/a.md (x) ===\n第五条の二　本文", "text_part": {"next_offset": None}}}[name]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text="event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": body["id"],
                                                                         "result": {"content": [{"type": "text", "text": ""}],
                                                                                    "structuredContent": sc}}) + "\n\n")
    return httpx.MockTransport(handler)


def test_client_cache_and_rate_limit(db):
    calls, slept = [], []
    c = GlobalLawClient(db, transport=_mcp_transport(calls, rate_limit_once=True), sleep=slept.append)
    r = c.search("中央選挙管理会", "japan/national/acts/act")
    assert r.lines[0][0].endswith("art-005-2.md") and r.caveats
    assert slept == [3.0]  # 'retry in 2 s' + 1
    c.search("中央選挙管理会", "japan/national/acts/act")  # 캐시
    assert calls.count("tools/call") == 2  # 429 한 번 + 성공 한 번, 두 번째는 캐시
    provs, _ = c.read(["p/a.md"])
    assert provs[0].text == "第五条の二　本文" and provs[0].last_change_date == "2026-09-03"


def test_client_error_result(db):
    def handler(req):
        body = json.loads(req.content)
        if body["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {}})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "result": {"isError": True, "content": [{"type": "text", "text": "That took longer than 30 seconds"}]}})
    c = GlobalLawClient(db, transport=httpx.MockTransport(handler))
    with pytest.raises(GlobalLawError):
        c.search("x", "france/national/acts/codes")


# ---------- 분해 ----------
def test_parse_plan_and_fixed_subtopics():
    data = {"subtopics": [{"id": "S1", "ko": "자격"}, {"id": "S2", "ko": "임기"}],
            "countries": {"jp": {"queries": {"S1": ["中央選挙管理会", "委員", "x", "y"]}, "laws": [{"name": "公職選挙法"}, {"bad": 1}]}}}
    p = parse_plan("q", data, ["jp", "uk"], None)
    assert [s.ko for s in p.subtopics] == ["자격", "임기"]
    assert p.countries["jp"].queries["S1"] == ["中央選挙管理会", "委員", "x"] and p.countries["jp"].laws == [{"name": "公職選挙法"}]
    assert p.countries["uk"].queries == {"S1": [], "S2": []}
    p2 = parse_plan("q", data, ["jp"], ["권한"])
    assert [s.ko for s in p2.subtopics] == ["권한"]
    assert Plan.from_json(p.to_json()).countries["jp"].laws == p.countries["jp"].laws


# ---------- 전체 흐름 (가짜 global-law + 가짜 LLM) ----------
class FakeGL:
    calls = 0

    def __init__(self):
        self.prov = {
            "japan/national/acts/act/1950/100/art-005-2.md": "（中央選挙管理会）\n\n第五条の二　中央選挙管理会は、委員五人をもつて組織する。\n９　委員の任期は、三年とする。",
            "japan/national/acts/act/1950/100/art-143.md": "第百四十三条　選挙運動のために使用する文書図画は、次の各号に掲げるもののほかは、掲示することができない。",
        }

    def find_act(self, name, prefix):
        return ActHit("japan/national/acts/act/1950/100", "公職選挙法") if name == "公職選挙法" and prefix.startswith("japan") else None

    def find_act_by_citation(self, citation, prefix):
        return None

    def list_folder(self, folder, limit=2000):
        if folder == "japan/national/acts/act/1950/100":
            return [(p, "") for p in self.prov], None
        return [], None

    def search(self, q, prefix, max_results=30):
        if prefix.startswith("france"):
            raise GlobalLawError("global-law 도구 오류: That took longer than 30 seconds and was stopped")
        lines = [(p, "") for p, t in self.prov.items() if q in t and p.startswith(prefix)]
        return SearchResult(q, prefix, lines, [], ["japan: record runs to 2026-11-02"])

    def read(self, paths, max_chars=60000):
        return [Provision(p, self.prov[p], True, "e-Gov", "2026-09-03") for p in paths if p in self.prov], []

    def call(self, tool, args, cache=True):
        return {"structuredContent": {}}


@pytest.fixture
def fapp(tmp_path):
    a = App(load_config(tmp_path, overrides={"embedding": {"korean_model": "hash-64"}}), use_keyring=False)

    class LLM:
        def __init__(self, key):
            pass

        def call(self, model, system, user, max_tokens):
            if "select which candidate" in system:
                ids = ["c0"] if "Sub-question (Korean): 임기" in user and "任期" in user.split("[c0]")[1].split("[c1]")[0] else []
                if "Sub-question (Korean): 임기" in user and not ids:
                    ids = ["c1"]
                return ProviderReply(text=json.dumps({"selected": [{"id": i, "paragraphs": ["９", "第百"]} for i in ids[:1]],
                                                      "none": not ids}), input_tokens=10, output_tokens=5, stop_reason="end_turn")
            if "help a Korean legal researcher" in system:
                return ProviderReply(text=json.dumps({"subtopics": [{"id": "S1", "ko": "임기"}],
                                                      "countries": {"jp": {"queries": {"S1": ["任期"]}, "laws": [{"name": "公職選挙法"}]}}}),
                                     input_tokens=10, output_tokens=10, stop_reason="end_turn")
            if "statute title" in system:
                return ProviderReply(text='{"japan/national/acts/act/1950/100": "공직선거법"}', input_tokens=5, output_tokens=5, stop_reason="end_turn")
            return ProviderReply(text="(중앙선거관리회)\n\n제5조의2 중앙선거관리회는 위원 5명으로 조직한다.\n9 위원의 임기는 3년으로 한다.",
                                 input_tokens=10, output_tokens=10, stop_reason="end_turn")

    a.llm.factories = {p: LLM for p in ("anthropic", "openai", "gemini")}
    a.llm.key_getter = lambda n: "k"
    a.llm.acknowledge_notice()
    return a


def test_pipeline_end_to_end(fapp):
    from lawscope.foreign.report import detail_rows, export
    from lawscope.foreign.search import run

    plan = parse_plan("선거관리기관의 장", {"subtopics": [{"id": "S1", "ko": "임기"}, {"id": "S2", "ko": "선거운동 문서"}],
                                       "countries": {"jp": {"queries": {"S1": ["任期 委員"], "S2": ["文書図画"]}, "laws": [{"name": "公職選挙法"}]},
                                                     "fr": {"queries": {"S1": ["mandat"]}, "laws": [{"name": "Code inexistant"}]}}},
                      ["jp", "fr"], None)
    res = run(fapp, plan, countries=["jp", "fr"], check_tier1=False, gl=FakeGL())
    jp = res.countries["jp"]
    assert jp.status == "정상" and jp.acts["japan/national/acts/act/1950/100"] == "公職選挙法"
    s1 = jp.subs["S1"]
    assert s1.status == "있음" and s1.label == "해당 조문 있음" and s1.chosen[0].cand.label == "第5条の2"
    assert s1.chosen[0].paragraphs == ["９"]  # '第百'은 항 번호 형식이 아니라 버림
    assert s1.chosen[0].warnings == [] and "임기" in s1.chosen[0].translation
    assert jp.subs["S2"].status == "없음" and "公職選挙法" in jp.subs["S2"].note
    assert jp.law_display("japan/national/acts/act/1950/100") == "공직선거법 (公職選挙法)"
    fr = res.countries["fr"]
    assert fr.rejected_laws == ["Code inexistant"] and all(sr.status == "없음" for sr in fr.subs.values())
    assert any("시간 초과" in c for c in fr.caveats)
    rows = res.summary_rows()
    assert rows[0]["S1"] == "第5条の2９" and rows[1]["S1"] == "없음"
    md = export(res, "md")
    assert "임기 — 해당 조문 있음" in md and "정상" not in md
    assert "## 요약" in md and "공직선거법 (公職選挙法) 第5条の2" in md and "Lexifina" in md
    assert any(r["number"] == "第5条の2９" for r in detail_rows(res))


def test_pipeline_without_llm_marks_candidates(fapp):
    from lawscope.foreign.search import run

    fapp.llm.key_getter = lambda n: None
    plan = parse_plan("q", {"subtopics": [{"id": "S1", "ko": "임기"}],
                            "countries": {"jp": {"queries": {"S1": ["任期"]}, "laws": [{"name": "公職選挙法"}]}}}, ["jp"], None)
    res = run(fapp, plan, countries=["jp"], check_tier1=False, gl=FakeGL())
    sr = res.countries["jp"].subs["S1"]
    assert sr.status == "후보" and "LLM 키 없음" in sr.note and sr.chosen
    assert sr.chosen[0].translation is None and "번역" in (sr.chosen[0].translation_note or "")


def test_foreign_web_pages(fapp):
    from fastapi.testclient import TestClient

    from lawscope.web.app import create_app

    c = TestClient(create_app(fapp))
    assert c.get("/foreign").status_code == 200
    r = c.get("/foreign", params={"q": "선거관리기관의 장의 임기", "countries": ["jp"]})
    assert r.status_code == 200 and "任期" in r.text and "검색 시작" in r.text and "Lexifina" in r.text
    r = c.get("/foreign/result")
    assert r.status_code == 200 and "아직 검색하지 않았습니다" in r.text
    assert c.get("/foreign/export", params={"fmt": "md"}, follow_redirects=False).status_code == 303


def test_translate_prompt_has_names_and_units():
    from lawscope.foreign.search import translate_system

    uk = translate_system("uk")
    assert "section=조, subsection=항, paragraph=목, sub-paragraph=호" in uk
    assert "연방선거관리관(Bundeswahlleiter)" in uk and "연방내무부" in uk
    assert "§=조, Absatz=항" in translate_system("de")


def test_excerpt_keeps_relevant_lines():
    from lawscope.foreign.search import excerpt

    text = "Article 3 Definitions\n" + "\n".join(f"({i}) term {i} means x x x x x x x x" for i in range(1, 80)) + \
        "\n(60b) 'deep fake' means AI-generated image, audio or video content"
    ex = excerpt(text, ["deep fake"], 300)
    assert ex.startswith("Article 3") and "deep fake" in ex and "…" in ex and len(ex) <= 400
    assert excerpt("short", ["x"]) == "short"


def test_verify_word_numbers_no_false_alarms():
    # 일본: 一の投票区 → '하나의 투표구' (10 이하 한자 수는 숫자로 없어도 됨)
    assert check("４　同一の政党は、一の投票区において、二人以上を選任できない。", "4 동일한 정당은 하나의 투표구에서 2인 이상을 선임할 수 없다.", "ja") == []
    # 캐나다: eighth day → 8일째 (서수)
    assert check("(3) Before the eighth day after the issue of the writ", "(3) 선거명령서 발부일부터 8일째 되는 날 전에는", "en") == []
    # 실제 오역은 잡는다: 三年 → 5년
    w = check("９　委員の任期は、三年とする。", "9 위원의 임기는 5년으로 한다.", "ja")
    assert w and "5" in w[0] and "원문에 없습니다" in w[0]
    # 11 이상의 한자 수는 번역에 있어야 한다
    assert check("百五十センチメートル", "150센티미터", "ja") == []
    assert check("百五十センチメートル", "15센티미터", "ja")
