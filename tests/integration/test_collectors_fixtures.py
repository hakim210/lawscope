"""녹화한 실제 응답(키 제거)으로 수집기 파서를 검증한다. 네트워크 없음."""

import json

import httpx
import pytest

from conftest import load_fixture
from lawscope.collectors import assembly as A
from lawscope.collectors import moleg as M
from lawscope.core.http import HttpClient


def http_with(db, tmp_path, payload):
    body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return HttpClient(db, tmp_path / "raw", min_interval_s={"default": 0},
                      transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)), sleep=lambda s: None)


# ---------- 국회 ----------
def test_parse_summary_and_no_data():
    total, rows = A.parse_response("BPMBILLSUMMARY", load_fixture("assembly/summary_2223097.json"))
    assert total == 1 and rows[0]["BILL_NO"] == "2223097" and "제안이유" in rows[0]["SUMMARY"]
    assert A.parse_response("BILLINFOPPSR", load_fixture("assembly/ppsr_gov_2223419.json")) == (0, [])


def test_parse_errors():
    with pytest.raises(A.AssemblyKeyError):
        A.parse_response("X", {"RESULT": {"CODE": "ERROR-290", "MESSAGE": "bad"}})
    with pytest.raises(A.AssemblyDailyLimit):
        A.parse_response("X", {"RESULT": {"CODE": "ERROR-337", "MESSAGE": "limit"}})


def test_proposers_count():
    _, rows = A.parse_response("BILLINFOPPSR", load_fixture("assembly/ppsr_2223097.json"))
    assert A.count_co_proposers(rows) == 11  # 발의자 12명 중 대표 1명 제외
    # 13대 샘플은 289행 중 5행(모두 '찬성자')만 담긴 부분 페이지 → 찬성자는 공동발의자로 세지 않음
    _, rows13 = A.parse_response("BILLINFOPPSR", load_fixture("assembly/ppsr_012102.json"))
    assert all(r["PPSR_ROLE"] == "찬성자" for r in rows13)
    assert A.count_co_proposers(rows13) is None
    assert A.count_co_proposers([]) is None


def test_detail_has_promulgation():
    _, rows = A.parse_response("ALLBILL", load_fixture("assembly/allbill_131436.json"))
    r = rows[0]
    assert r["PROM_NO"] == "4462" and r["PROM_DT"] == "1991-12-31"


def test_client_get_summary(db, tmp_path):
    c = A.AssemblyClient(http_with(db, tmp_path, load_fixture("assembly/summary_2223097.json")), "k")
    text, src = c.get_summary("2223097")
    assert text.startswith("제안이유") and src.endpoint == "BPMBILLSUMMARY" and "KEY" not in src.params


def test_client_requires_key(db, tmp_path):
    c = A.AssemblyClient(http_with(db, tmp_path, {}), None)
    with pytest.raises(A.AssemblyKeyError):
        c.get_summary("1")


def test_term_periods():
    t = {p.age: p for p in A.term_periods()}
    assert str(t[13].start) == "1988-05-30" and str(t[22].end) == "2028-05-29"
    from datetime import date

    assert A.ages_for_range(date(2000, 1, 1), date(2020, 12, 31)) == [15, 16, 17, 18, 19, 20, 21]


# ---------- 법제처 ----------
def test_list_versions_dedups_by_mst(db, tmp_path):
    p1 = load_fixture("moleg/s_eflaw_LID.json")
    p2 = load_fixture("moleg/s_eflaw_LID_p2.json")
    pages = iter([p1, p2])
    http = HttpClient(db, tmp_path / "raw", min_interval_s={"default": 0}, sleep=lambda s: None,
                      transport=httpx.MockTransport(lambda r: httpx.Response(200, json=next(pages))))
    vers = M.MolegClient(http, "oc").list_versions("001725")
    assert len(vers) == 105  # 117 시행일 행 → 고유 법령일련번호 105 (api_notes §2.3)
    first = vers[0]
    assert first.mst == "62350" and first.rev_kind == "제정" and first.prom_no == "04739"
    assert sum(v.is_other_law_amendment for v in vers) == 40


def test_parse_single_article_object():
    law = load_fixture("moleg/b_eflaw_62350_jo9.json")["법령"]
    arts = M.parse_articles(law, mst="62350")
    assert len(arts) == 1
    a = arts[0]
    assert a.jo_code == "000900" and a.title == "공무원의 중립의무등"
    assert [p.no for p in a.paragraphs] == ["①", "②"]
    assert a.moved_from.value is None  # "000000"은 이동 없음


def test_article_history(db, tmp_path):
    c = M.MolegClient(http_with(db, tmp_path, load_fixture("moleg/s_lsJoHstInf_jo9.json")), "oc")
    rows, _ = c.article_history("001725", "000900")
    assert rows[0]["mst"] == "62350" and rows[0]["reason"] == "제정"
    assert len(rows) == 12


def test_auth_failure_message(db, tmp_path):
    c = M.MolegClient(http_with(db, tmp_path, load_fixture("moleg/s_badOC.txt")), "bad")
    with pytest.raises(M.MolegAuthError, match="IP"):
        c.find_law("공직선거법")


def test_find_law(db, tmp_path):
    c = M.MolegClient(http_with(db, tmp_path, load_fixture("moleg/s_law.json")), "oc")
    rows = c.find_law("공직선거법")
    assert rows[0]["law_id"] == "001725"


def test_jo_helpers_and_normalize():
    assert M.jo_code(10, 2) == "001002"
    assert M.parse_jo_text("제10조의2(정의)") == "001002"
    assert M.normalize_article_text("①선거는 공정하게 한다. <개정 2006.2.21, 2016.1.6>") == "①선거는 공정하게 한다."


def test_amending_law_parsed_from_buchik():
    law = {"기본정보": {"공포번호": "21857"},
           "부칙": {"부칙단위": [{"부칙공포번호": "21857", "부칙내용": [["부칙(형사소송법) <제21857호,2026.8.4>"], ["제1조(시행일) ..."]]}]}}
    f = M.amending_law_from_version(law)
    assert f.value == "형사소송법"
    assert M.amending_law_from_version({"기본정보": {"공포번호": "1"}}).value is None
