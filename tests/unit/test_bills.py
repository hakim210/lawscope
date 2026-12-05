import json
from datetime import date

import pytest

from conftest import load_fixture
from lawscope.bills.search import PeriodSpec, parse_term_range, proposer_display, search_bills
from lawscope.bills.stage import compute_stage, plenary_date
from lawscope.bills.summary import numbers_not_in_source
from lawscope.bills.sync import _upsert_bills
from lawscope.core.app import App
from lawscope.core.config import load_config
from lawscope.core.models import Status
from lawscope.core.search import DocInput


# ---------- 단계 판정 ----------
def test_stage_final_result_wins():
    row = load_fixture("assembly/tvb_age13.json")["TVBPMBILL11"][1]["row"][0]
    st = compute_stage(row)
    assert st.value == "수정가결" and "PROC_RESULT_CD" in st.basis
    d, s, _ = plenary_date(row)
    assert d == "1991-12-17" and s == Status.OK


def test_stage_pending_and_order():
    pending = load_fixture("assembly/tvb_age22.json")["TVBPMBILL11"][1]["row"][0]
    st = compute_stage(pending)
    assert st.value == "접수"
    assert plenary_date(pending)[1] == Status.NA
    assert compute_stage({"COMMITTEE_DT": "2026-01-01"}).value == "소관위 회부"
    assert compute_stage({"COMMITTEE_DT": "x", "CMT_PRESENT_DT": "y"}).value == "소관위 상정"
    assert compute_stage({"COMMITTEE_DT": "x"}, {"present_dt": "2026-02-01"}).value == "소위 심사"
    assert compute_stage({"CMT_PROC_DT": "x", "CMT_PROC_RESULT_CD": "수정가결"}).value == "소관위 의결 (수정가결)"
    assert compute_stage({"LAW_SUBMIT_DT": "x"}).value == "법사위 체계자구심사"
    assert compute_stage({"LAW_PROC_DT": "x", "LAW_PROC_RESULT_CD": "원안가결"}).value.startswith("본회의 부의")
    assert compute_stage({}).status == Status.UNVERIFIED


def test_plenary_date_na_for_absorbed():
    d, s, note = plenary_date({"PROC_RESULT_CD": "대안반영폐기", "PROC_DT": "2026-12-02"})
    assert d is None and s == Status.NA and note == "대안반영폐기"


# ---------- 기간 ----------
def test_period_intersection():
    assert PeriodSpec(21, 21).ages() == [21]
    assert PeriodSpec(from_date=date(2000, 1, 1), to_date=date(2020, 12, 31)).ages() == [15, 16, 17, 18, 19, 20, 21]
    assert PeriodSpec(21, 22, date(2025, 1, 1), None).ages() == [22]
    assert PeriodSpec(13, 14, date(2020, 1, 1), None).ages() == []
    assert parse_term_range("13-21") == (13, 21) and parse_term_range("21") == (21, 21)


def test_proposer_display():
    base = {"proposer_kind": "의원", "rep_proposer": "홍길동", "proposer_text": "홍길동의원 등 10인", "co_proposer_count": 9}
    assert proposer_display(base) == "홍길동 외 9인"
    assert "미확인" in proposer_display({**base, "co_proposer_count": None})
    assert proposer_display({**base, "proposer_kind": "정부"}) == "정부"
    old = {"proposer_kind": "의원", "rep_proposer": "김용환", "proposer_text": "김용환의원 외 216인", "co_proposer_count": 0}
    assert proposer_display(old) == "김용환 (공동발의자 없음, 찬성자 216인)"
    assert proposer_display({**old, "proposer_text": "조세형의원등 2인 외 68인", "co_proposer_count": 1}) == "김용환 외 1인 (찬성자 68인)"
    chair = {**base, "proposer_kind": "위원장", "proposer_text": "행정안전위원장"}
    assert proposer_display({**chair, "name": "공직선거법 일부개정법률안(대안)"}) == "행정안전위원장(위원회 대안)"
    assert proposer_display({**chair, "name": "공직선거및선거부정방지법 일부개정법률안"}) == "행정안전위원장(위원회안)"


def test_numbers_check():
    src = "후보자 중 100분의 50 이상을 여성으로 추천하도록 함."
    assert numbers_not_in_source("100분의 50 이상 여성 추천", src) == []
    assert numbers_not_in_source("2024년부터 100분의 50", src) == ["2024"]


# ---------- 검색 전체 흐름 (임시 DB, 테스트용 인코더) ----------
@pytest.fixture
def mini_app(tmp_path):
    cfg = load_config(tmp_path, overrides={"embedding": {"korean_model": "hash-64"}})
    a = App(cfg, use_keyring=False)
    rows = [
        {"BILL_ID": "B1", "BILL_NO": "2100001", "AGE": "21", "BILL_NAME": "공직선거법 일부개정법률안",
         "PROPOSER": "홍길동의원 등 10인", "PROPOSER_KIND": "의원", "RST_PROPOSER": "홍길동", "PROPOSE_DT": "2020-06-10",
         "PROC_RESULT_CD": "대안반영폐기", "PROC_DT": "2021-01-01", "LINK_URL": "https://example/1"},
        {"BILL_ID": "B2", "BILL_NO": "2100002", "AGE": "21", "BILL_NAME": "공직선거법 일부개정법률안(대안)",
         "PROPOSER": "행정안전위원장", "PROPOSER_KIND": "위원장", "PROPOSE_DT": "2020-12-30",
         "PROC_RESULT_CD": "원안가결", "PROC_DT": "2021-01-08", "LINK_URL": "https://example/2"},
        {"BILL_ID": "B3", "BILL_NO": "2200003", "AGE": "22", "BILL_NAME": "도로교통법 일부개정법률안",
         "PROPOSER": "정부", "PROPOSER_KIND": "정부", "PROPOSE_DT": "2024-07-01", "LINK_URL": "https://example/3"},
    ]
    _upsert_bills(a.db, rows)
    texts = {"2100001": "비례대표 후보자 추천 시 여성을 홀수 순번에 추천하도록 함. 정당의 의무를 강화함.",
             "2100002": "여성 비례대표 후보 추천 의무를 정비하고 위반 시 등록을 무효로 함.",
             "2200003": "도로에서 개인형 이동장치 안전모 착용을 의무화함."}
    for no, t in texts.items():
        a.db.execute("INSERT INTO bill_summaries(bill_no, text, fetched_at) VALUES(?,?,?)", (no, t, "now"))
    a.db.execute("INSERT INTO bill_alt_links(orig_bill_id, alt_bill_id, source) VALUES('B1','B2','test')")
    a.db.execute("UPDATE bills SET co_proposer_count=9 WHERE bill_id='B1'")
    a.db.commit()
    idx = a.search_index()
    idx.index_documents("bill", [DocInput("B1", texts["2100001"], 21, 20200610),
                                 DocInput("B2", texts["2100002"], 21, 20201230),
                                 DocInput("B3", texts["2200003"], 22, 20240701)])
    return a


def test_search_end_to_end(mini_app):
    res = search_bills(mini_app, "여성 비례대표후보 순번", PeriodSpec(21, 21), with_summary=True)
    assert [r.bill_no for r in res.rows][:2] and all(r.age == 21 for r in res.rows)
    b1 = next(r for r in res.rows if r.bill_no == "2100001")
    assert b1.stage.value == "대안반영폐기" and b1.alt_bill_no.value == "2100002"
    assert b1.proposer == "홍길동 외 9인"
    assert b1.plenary_date.status == Status.NA
    assert b1.summary.value is None and "LLM" in (b1.summary.note or "")  # 키·고지 없음 → 미확인
    assert all(e.text in mini_app.db.execute("SELECT text FROM documents WHERE doc_key=?", (r.bill_id,)).fetchone()[0]
               for r in res.rows for e in r.evidence)
    disp = b1.as_display()
    assert "반영 대안: 2100002" in disp["stage"]
    assert mini_app.db.execute("SELECT COUNT(*) FROM run_log WHERE module='M1'").fetchone()[0] == 1


def test_search_filters(mini_app):
    res = search_bills(mini_app, "의무", PeriodSpec(), proposer_kind=["정부"], with_summary=False)
    assert [r.bill_no for r in res.rows] == ["2200003"]
    res = search_bills(mini_app, "여성", PeriodSpec(), status=["원안가결"], with_summary=False)
    assert [r.bill_no for r in res.rows] == ["2100002"]
    res = search_bills(mini_app, "여성", PeriodSpec(13, 14, date(2020, 1, 1)), with_summary=False)
    assert res.rows == [] and res.warnings


def test_web_pages(mini_app):
    from fastapi.testclient import TestClient

    from lawscope.web.app import create_app

    c = TestClient(create_app(mini_app))
    r = c.get("/", params={"q": "여성 비례대표", "from_term": "21", "to_term": "21"})
    assert r.status_code == 200 and "2100001" in r.text and "반영 대안" in r.text
    r = c.get("/export", params={"fmt": "csv", "q": "여성 비례대표"})
    assert r.status_code == 200 and "의안번호" in r.content.decode("utf-8-sig")
    assert c.get("/settings").status_code == 200
    r = c.post("/settings/ack", follow_redirects=False)
    assert r.status_code == 303 and mini_app.llm.notice_acknowledged()


def test_eval_m1(mini_app, tmp_path):
    from lawscope.evaluation import run_eval, write_report

    ans = tmp_path / "answers"
    ans.mkdir()
    (ans / "topics.csv").write_text("topic_id,module,query,from_term,to_term\nT1,M1,여성 비례대표,21,21\nT2,M2,공직선거법,,\n",
                                    encoding="utf-8-sig")
    (ans / "m1_answers.csv").write_text("topic_id,bill_no,relevant\nT1,2100001,1\nT1,2100002,1\nT1,2199999,1\n", encoding="utf-8")
    res = run_eval(mini_app, ans, with_summary=False)
    m1 = res[0]
    assert m1.measured["정답 수"] == 3 and m1.measured["상위20 중 찾은 건수"] == 2
    assert m1.measured["관련 없는 건수"] == 0 and m1.verdict == "목표 이내"
    assert res[1].module == "M2" and "법제처" in res[1].note  # 테스트 앱에는 법제처 인증값이 없음
    assert write_report(res, tmp_path / "out").exists()


def test_web_search_with_parallel_summaries_does_not_deadlock(mini_app):
    """웹 요청 처리 중 요약 스레드가 db_lock(=llm_lock)을 쓰므로, 요청 전체를 db_lock으로 잠그면 교착된다(회귀 방지)."""
    import threading

    from fastapi.testclient import TestClient

    from lawscope.core.llm_client import ProviderReply
    from lawscope.web.app import create_app

    class Fake:
        def __init__(self, key):
            pass

        def call(self, model, system, user, max_tokens):
            return ProviderReply(text="여성 후보 추천 의무를 정비함.", input_tokens=10, output_tokens=5, stop_reason="end_turn")

    mini_app.llm.factories = {p: Fake for p in ("anthropic", "openai", "gemini")}
    mini_app.llm.key_getter = lambda name: "test-key"
    mini_app.llm.acknowledge_notice()
    c = TestClient(create_app(mini_app))
    out = {}
    t = threading.Thread(target=lambda: out.update(r=c.get("/", params={"q": "여성 비례대표", "summary": "1"})), daemon=True)
    t.start()
    t.join(30)
    assert not t.is_alive(), "웹 검색이 30초 안에 끝나지 않음(교착 의심)"
    assert out["r"].status_code == 200 and "여성 후보 추천 의무를 정비함." in out["r"].text
