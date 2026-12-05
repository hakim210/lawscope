"""인수 시나리오 (tests/scenarios/*.yaml). 실제 법제처 API와 수집된 의안 DB가 필요하다(LAWSCOPE_LIVE=1).

기대값이 비어 있으면 도구 결과를 보여 주고 건너뛴다. 사용자가 결과를 검토해 기대값을 채우면 그때부터 검증한다.
"""

from pathlib import Path

import pytest
import yaml

SCEN = Path(__file__).resolve().parents[1] / "scenarios"


@pytest.mark.live
@pytest.mark.parametrize("path", sorted(SCEN.glob("*.yaml")), ids=lambda p: p.stem)
def test_history_scenario(path):
    from lawscope.core.app import make_app
    from lawscope.history.trace import trace

    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    res = trace(make_app(), spec["law"], keyword=spec["keyword"])
    # 키워드가 사라지고 새 표현이 등장한 회차
    found = []
    for e in res.timeline:
        new = {b for _, b, _ in e.replacements}
        if any(any(t in b for b in new) for t in spec.get("new_terms", [])):
            found.append(e)
    summary = [f"{e.version.prom_date} 제{e.version.prom_no_int}호 {e.version.rev_kind} / 의안 {e.match.display()}"
               for e in found]
    exp = spec.get("expected") or {}
    if not any(exp.get(k) for k in ("prom_date", "prom_no", "bill_no")):
        pytest.skip("기대값 미입력 — 도구 결과: " + (" | ".join(summary) or "해당 회차 없음"))
    assert found, "새 표현이 등장한 회차를 찾지 못함"
    hit = [e for e in found
           if (not exp.get("prom_date") or str(e.version.prom_date) == str(exp["prom_date"]))
           and (not exp.get("prom_no") or e.version.prom_no_int == int(exp["prom_no"]))]
    assert hit, f"기대 회차와 다름. 도구 결과: {summary}"
    if exp.get("bill_no"):
        assert any(b.bill_no == str(exp["bill_no"]) for e in hit for b in e.match.bills), f"의안번호 불일치: {summary}"
