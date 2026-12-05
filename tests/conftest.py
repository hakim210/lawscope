import json
import os
from pathlib import Path

import pytest

from lawscope.core.store import open_db

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(rel: str):
    p = FIXTURES / rel
    text = p.read_text(encoding="utf-8")
    return json.loads(text) if p.suffix == ".json" else text


@pytest.fixture
def db():
    conn = open_db(None)
    yield conn
    conn.close()


def pytest_collection_modifyitems(config, items):
    live = os.environ.get("LAWSCOPE_LIVE") == "1"
    embed = os.environ.get("LAWSCOPE_EMBED") == "1"
    for item in items:
        if "live" in item.keywords and not live:
            item.add_marker(pytest.mark.skip(reason="LAWSCOPE_LIVE=1 일 때만 실행"))
        if "gpu" in item.keywords and not embed:
            item.add_marker(pytest.mark.skip(reason="LAWSCOPE_EMBED=1 일 때만 실행"))
