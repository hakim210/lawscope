"""실제 API 소량 호출로 필드명 변경을 감지한다. LAWSCOPE_LIVE=1 일 때만 실행.

키는 .env/키체인/환경변수에서 읽는다. 키가 없으면 건너뛴다.
"""

import pytest

from lawscope.core.app import make_app

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    import os
    from pathlib import Path

    a = make_app(Path(__file__).resolve().parents[2])
    # 테스트용 DB는 임시 폴더에
    a.config.values["paths"]["data_dir"] = str(tmp_path_factory.mktemp("live"))
    return a


def test_assembly_fields(app):
    if not app.keys.get("ASSEMBLY_API_KEY"):
        pytest.skip("ASSEMBLY_API_KEY 없음")
    _, rows, _ = app.assembly._call("TVBPMBILL11", {"AGE": "22"}, page_size=3, cache=False)
    for f in ("BILL_ID", "BILL_NO", "BILL_NAME", "PROPOSER_KIND", "PROPOSE_DT", "LINK_URL", "PROC_RESULT_CD"):
        assert f in rows[0], f
    text, _ = app.assembly.get_summary(rows[0]["BILL_NO"])
    assert text is None or len(text) > 0


def test_moleg_fields(app):
    if not app.keys.get("MOLEG_OC"):
        pytest.skip("MOLEG_OC 없음")
    rows = app.moleg.find_law("공직선거법")
    assert rows and rows[0]["law_id"] == "001725"
    hist, _ = app.moleg.article_history("001725", "000900")
    assert hist and hist[0]["mst"]
