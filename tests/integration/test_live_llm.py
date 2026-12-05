"""실제 LLM 1회 호출(공개 의안 텍스트). LAWSCOPE_LIVE=1 일 때만 실행. 임시 DB를 쓴다."""

import json
from pathlib import Path

import pytest

from conftest import load_fixture
from lawscope.core.app import make_app
from lawscope.core.llm_client import PROVIDER_KEY, LLMClient
from lawscope.core.store import open_db

pytestmark = pytest.mark.live


def test_live_summary_call(tmp_path):
    app = make_app(Path(__file__).resolve().parents[2])
    provider = app.config.get("llm.provider")
    if not app.keys.get(PROVIDER_KEY[provider]):
        pytest.skip(f"{PROVIDER_KEY[provider]} 없음")
    db = open_db(tmp_path / "t.sqlite")
    c = LLMClient(db, tmp_path / "logs", app.config.get("llm"), app.keys.get)
    c.acknowledge_notice()  # 임시 DB에서만(테스트용)
    summary = load_fixture("assembly/summary_2223097.json")["BPMBILLSUMMARY"][1]["row"][0]["SUMMARY"]
    r = c.complete("summary", "다음 법률안의 제안이유 및 주요내용을 한국어 두 문장으로 요약하라. 원문에 없는 숫자·날짜를 넣지 마라.",
                   summary, max_tokens=800)
    assert r.text.strip()
    assert r.input_tokens and r.output_tokens
    log = json.loads(Path(db.execute("SELECT request_path FROM llm_log").fetchone()[0]).read_text(encoding="utf-8"))
    assert log["response"]["text"] == r.text
    print(f"\n[{r.provider}/{r.model}] in={r.input_tokens} out={r.output_tokens} ${r.cost_usd:.6f}\n{r.text}")
