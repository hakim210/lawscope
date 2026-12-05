"""M2 개정 이력: 네트워크 없이 가짜 법제처 응답으로 검증."""

from datetime import date

import pytest

from lawscope.bills.sync import _upsert_bills
from lawscope.collectors.moleg import abolished_law_names, parse_articles
from lawscope.core.app import App
from lawscope.core.config import load_config
from lawscope.core.models import LawVersion, Status
from lawscope.history.diff import char_diff, containment, render_html, render_text, similarity
from lawscope.history.match import law_name_key, match_bills
from lawscope.history.trace import HistoryError, jo_label, trace


# ---------- diff ----------
def test_char_diff_and_render():
    segs = char_diff("투표구선거관리위원회는 투표를 관리한다", "투표관리관은 투표를 관리한다")
    assert "".join(s.text for s in segs if s.op != "insert") == "투표구선거관리위원회는 투표를 관리한다"
    assert "".join(s.text for s in segs if s.op != "delete") == "투표관리관은 투표를 관리한다"
    txt = render_text(segs)
    assert "[-" in txt and "{+" in txt
    assert "<del>" in render_html(segs) and "<ins>" in render_html(segs)
    long_equal = char_diff("가" * 300 + "나", "가" * 300 + "다")
    assert "…" in render_text(long_equal, context=20)


def test_similarity_and_containment():
    assert similarity("투표소를 설치한다", "투표소를 설치한다") == 1.0
    assert similarity("투표소를 설치한다", "예산을 편성한다") < 0.2
    assert containment("투표소 설치", "읍면동선관위는 투표소 설치를 한다") > 0.6


# ---------- 의안 매칭 ----------
def test_law_name_key():
    assert law_name_key("공직선거및선거부정방지법중개정법률안(대안)") == "공직선거및선거부정방지법"
    assert law_name_key("공직선거법 일부개정법률안") == "공직선거법"
    assert law_name_key("대통령직인수에관한법률안") == "대통령직인수에관한법률"
    assert law_name_key("신문 등의 자유와 기능보장에 관한 법률") == "신문등의자유와기능보장에관한법률"


# ---------- 수집기 파싱 ----------
def test_abolished_law_names_and_list_content():
    law = {"기본정보": {"공포번호": "04739"},
           "부칙": {"부칙단위": [{"부칙내용": [["부칙 <제4739호,1994.3.16>", "제1조 (시행일) 이 법은 공포한 날부터 시행한다.",
                                          "제2조 (폐지법률) 대통령선거법ㆍ국회의원선거법 및 지방자치단체의장선거법은 이를 폐지한다."]]},
                              {"부칙내용": ["부칙 <제9999호,2000.1.1>", "제2조 (폐지법률) 다른법은 이를 폐지한다."]}]}}
    assert abolished_law_names(law) == ["대통령선거법", "국회의원선거법", "지방자치단체의장선거법"]
    arts = parse_articles({"조문": {"조문단위": [
        {"조문번호": "3", "조문여부": "조문", "조문내용": "제3조(정의)", "항": [{"항번호": "①", "항내용": ["①첫째", "  둘째 줄"]}]},
    ]}}, "X", "1")
    assert arts[0].full_text() == "제3조(정의)\n①첫째\n  둘째 줄"


# ---------- 가짜 법제처 ----------
def _unit(no, text, title=None, kind="조문"):
    return {"조문번호": str(no), "조문여부": kind, "조문제목": title, "조문내용": text,
            "조문이동이전": "000000", "조문이동이후": "000000"}


class FakeMoleg:
    """선행법(OLD) → 후속법(NEW). NEW 3회차: 제정(100) → 일부개정(200, 키워드 소멸) → 일부개정(300, 조문 이동)."""

    def __init__(self):
        self.calls = []
        self.laws = {
            "OLD": [("O1", "옛선거법", date(1980, 1, 1), "01000", "제정"),
                    ("O2", "옛선거법", date(1990, 1, 1), "00100", "타법폐지")],
            "NEW": [("N1", "새선거법", date(1990, 1, 1), "00100", "제정"),
                    ("N2", "새선거법", date(2005, 8, 4), "00200", "일부개정"),
                    ("N3", "새선거법", date(2010, 1, 1), "00300", "일부개정")],
        }
        a1 = "제1조(투표소) 투표구선거관리위원회는 투표구마다 투표소를 설치하여야 한다."
        a2 = "제2조(참관) 투표구선거관리위원회는 투표참관인으로 하여금 투표상황을 참관하게 하여야 한다."
        a3 = "제3조(예산) 선거 비용은 국가가 부담한다."
        b1 = "제1조(투표소) 읍ㆍ면ㆍ동선거관리위원회는 투표구마다 투표소를 설치하여야 한다."
        b2 = "제2조(참관) 투표관리관은 투표참관인으로 하여금 투표상황을 참관하게 하여야 한다."
        self.bodies = {
            "O1": [_unit(1, "제1조(투표소) 투표구선거관리위원회는 투표소를 둔다.")],
            "N1": [_unit(1, a1, "투표소"), _unit(2, a2, "참관"), _unit(3, a3, "예산"), _unit(3, "제1장 총칙", kind="전문")],
            "N2": [_unit(1, b1, "투표소"), _unit(2, b2, "참관"), _unit(3, a3 + " <개정 2005.8.4>", "예산")],
            # 제1조 내용이 제5조로 옮겨 감(같은 번호 자리는 다른 내용)
            "N3": [_unit(1, "제1조(목적) 이 법은 선거의 공정을 목적으로 한다.", "목적"), _unit(2, b2, "참관"),
                   _unit(3, a3, "예산"), _unit(5, b1.replace("제1조", "제5조"), "투표소")],
        }

    def find_law(self, name, exact=True):
        return [{"law_id": "NEW", "name": "새선거법"}] if name == "새선거법" else []

    def search_law_ids(self, name):
        return [{"law_id": "OLD", "name": name}] if name == "옛선거법" else []

    def list_versions(self, law_id, max_age_s=None):
        return [LawVersion(law_id=law_id, mst=m, law_name=n, prom_date=d, prom_no=p, eff_date=d, rev_kind=k)
                for m, n, d, p, k in self.laws[law_id]]

    def get_version(self, mst, eff_date=None, jo=None):
        self.calls.append(mst)
        law = next(lid for lid, vs in self.laws.items() if any(v[0] == mst for v in vs))
        v = next(v for v in self.laws[law] if v[0] == mst)
        body = {"기본정보": {"공포번호": v[3]}, "조문": {"조문단위": self.bodies.get(mst, [])}}
        if mst == "N1":
            body["부칙"] = {"부칙단위": [{"부칙내용": ["부칙 <제100호,1990.1.1>", "제2조 (폐지법률) 옛선거법은 이를 폐지한다."]}]}
        return body, None


@pytest.fixture
def happ(tmp_path):
    cfg = load_config(tmp_path, overrides={"embedding": {"korean_model": "hash-64"}})
    a = App(cfg, use_keyring=False)
    a.__dict__["moleg"] = FakeMoleg()
    _upsert_bills(a.db, [
        {"BILL_ID": "B200", "BILL_NO": "1720000", "AGE": "17", "BILL_NAME": "새선거법 일부개정법률안",
         "PROPOSER": "정치개혁특별위원장", "PROPOSER_KIND": "위원장", "PROPOSE_DT": "2005-06-29",
         "PROC_RESULT_CD": "원안가결", "PROC_DT": "2005-06-30", "LINK_URL": "https://example/200"},
        {"BILL_ID": "B300", "BILL_NO": "1830000", "AGE": "18", "BILL_NAME": "새선거법 일부개정법률안(대안)",
         "PROPOSER": "행정안전위원장", "PROPOSER_KIND": "위원장", "PROPOSE_DT": "2009-12-01",
         "PROC_RESULT_CD": "원안가결", "PROC_DT": "2009-12-20", "LINK_URL": "https://example/300"},
        {"BILL_ID": "B301", "BILL_NO": "1820001", "AGE": "18", "BILL_NAME": "새선거법 일부개정법률안",
         "PROPOSER": "홍길동의원 등 10인", "PROPOSER_KIND": "의원", "PROPOSE_DT": "2009-01-01",
         "PROC_RESULT_CD": "대안반영폐기", "PROC_DT": "2009-12-20", "LINK_URL": "https://example/301"},
    ])
    a.db.execute("UPDATE bills SET prom_date='2005-08-04', prom_no='200', plenary_result='원안가결' WHERE bill_id='B200'")
    a.db.execute("UPDATE bills SET prom_date='2010-01-01', prom_no='300', plenary_result='원안가결' WHERE bill_id='B300'")
    a.db.execute("INSERT INTO bill_alt_links(orig_bill_id, alt_bill_id, source) VALUES('B301','B300','test')")
    a.db.commit()
    return a


def test_keyword_trace_finds_disappearance_and_bill(happ):
    res = trace(happ, "새선거법", keyword="투표구선거관리위원회")
    assert [ln.law_id for ln in res.lineage] == ["OLD"]
    assert "공포번호 일치" in res.lineage[0].basis
    e = next(x for x in res.timeline if x.version.mst == "N2")
    assert e.match.status == Status.OK and e.match.bills[0].bill_no == "1720000"
    assert "공포일자+공포번호" in e.match.basis
    assert {c.change_type for c in e.changes} == {"키워드 소멸"}
    repl = {(a, b) for a, b, _ in e.replacements}
    assert ("투표구선거관리위원회는", "읍ㆍ면ㆍ동선거관리위원회는") in repl
    assert ("투표구선거관리위원회는", "투표관리관은") in repl
    assert any("소멸" in x and "2005-08-04" in x for x in res.keyword_events())
    # '<개정 …>' 주석만 붙은 제3조는 변경으로 잡지 않는다
    assert all("제3조" not in c.label() for c in e.changes)
    # 첫 수록 회차(선행법 포함)는 기준선
    assert any(x.baseline and x.version.law_id == "OLD" for x in res.timeline)
    rows = res.rows()
    assert rows and all("prom_date" in r for r in rows)


def test_article_trace_follows_move_and_links_absorbed(happ):
    res = trace(happ, "새선거법", article="제5조", reverse=True)
    assert res.timeline[0].version.mst == "N3"  # 역추적: 최신부터
    n3 = res.timeline[0]
    assert any(m.kind == "이동" and m.sources == ["000100"] and m.targets == ["000500"] for m in n3.moves)
    assert [b.bill_no for b in n3.absorbed] == ["1820001"]
    n2 = next(x for x in res.timeline if x.version.mst == "N2")
    assert n2.changes[0].change_type == "개정"
    n1 = next(x for x in res.timeline if x.version.mst == "N1")
    assert n1.baseline and n1.changes[0].change_type == "신설"
    assert n1.match.status == Status.UNVERIFIED  # 국회 데이터 범위 밖


def test_full_history_and_errors(happ):
    res = trace(happ, "새선거법", with_predecessors=False)
    assert [e.version.mst for e in res.timeline] == ["N1", "N2", "N3"]
    assert happ.moleg.calls == []  # 연혁 전체 모드는 본문을 받지 않는다
    with pytest.raises(HistoryError):
        trace(happ, "없는법")
    with pytest.raises(HistoryError):
        trace(happ, "새선거법", article="제9조")
    assert jo_label("001002") == "제10조의2"


def test_match_candidate_when_prom_no_missing(happ):
    _upsert_bills(happ.db, [{"BILL_ID": "B150", "BILL_NO": "150425", "AGE": "15", "BILL_NAME": "새선거법중개정법률안(대안)",
                             "PROPOSER": "행정자치위원장", "PROPOSER_KIND": "위원장", "PROPOSE_DT": "1996-12-13",
                             "PROC_RESULT_CD": "원안가결", "PROC_DT": "1996-12-13"}])
    happ.db.execute("UPDATE bills SET plenary_result='원안가결', plenary_date='1996-12-13' WHERE bill_id='B150'")
    m = match_bills(happ.db, date(1997, 1, 13), 5262, ["새선거법"])
    assert m.candidate and m.status == Status.UNVERIFIED and m.bills[0].bill_no == "150425"
    assert "후보" in m.display()
    assert match_bills(happ.db, date(1997, 1, 13), 5262, ["다른법"]).bills == []


def test_history_web(happ):
    from fastapi.testclient import TestClient

    from lawscope.web.app import create_app

    c = TestClient(create_app(happ))
    r = c.get("/history", params={"law": "새선거법", "keyword": "투표구선거관리위원회", "pred": "1"})
    assert r.status_code == 200 and "1720000" in r.text and "<ins>" in r.text
    r = c.get("/history/export", params={"fmt": "md", "law": "새선거법", "article": "제5조"})
    assert r.status_code == 200 and "공포일" in r.content.decode("utf-8")
    assert "오류" in c.get("/history", params={"law": "없는법"}).text


def test_eval_m2(happ, tmp_path):
    from lawscope.evaluation import run_eval

    ans = tmp_path / "answers"
    ans.mkdir()
    (ans / "topics.csv").write_text("topic_id,module,query\nH1,M2,새선거법\n", encoding="utf-8-sig")
    (ans / "m2_answers.csv").write_text(
        "topic_id,prom_date,prom_no,bill_no\nH1,2005-08-04,200,1720000\nH1,2010-01-01,300,1899999\n"
        "H1,1990-01-01,100,\nH1,2020-01-01,999,1\n", encoding="utf-8")
    r = run_eval(happ, ans, with_summary=False)[0]
    assert r.measured["정답 회차 수"] == 4
    assert r.measured["일치"] == 2  # 2005 회차 + 1990(정답 '의안 없음', 도구도 미연결)
    assert r.measured["불일치"] == 1 and r.measured["연혁에 없는 회차"] == 1


def test_confirmed_lineage_file():
    from lawscope.history.sync import Lineage, confirmed_links

    assert ("001724", "001725") in confirmed_links()
    assert Lineage("001724", "국회의원선거법", "001725", "04739", "x").confirmed
    assert not Lineage("OLD", "옛선거법", "NEW", "00100", "x").confirmed


def test_offline_fallback_uses_stored_data(happ):
    from lawscope.collectors.moleg import MolegAuthError

    trace(happ, "새선거법", keyword="투표구선거관리위원회")  # 저장(온라인)

    class Down(FakeMoleg):
        def _fail(self, *a, **k):
            raise MolegAuthError("법제처 사용자 검증에 실패했습니다.")
        find_law = list_versions = get_version = search_law_ids = _fail

    happ.__dict__["moleg"] = Down()
    res = trace(happ, "새선거법", keyword="투표구선거관리위원회")
    assert any("저장된 자료" in w for w in res.warnings)
    assert any(e.version.mst == "N2" for e in res.timeline)
    with pytest.raises(HistoryError):
        trace(happ, "저장안된법")
