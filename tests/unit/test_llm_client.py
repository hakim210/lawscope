import json
from datetime import datetime

import pytest

from lawscope.core.config import DEFAULTS
from lawscope.core.llm_client import (
    BudgetExceeded,
    LLMClient,
    LLMUnavailable,
    NoticeNotAcknowledged,
    ProviderReply,
    PurposeNotAllowed,
)


class FakeAdapter:
    def __init__(self, key):
        self.calls = []

    def call(self, model, system, user, max_tokens):
        self.calls.append((model, system, user))
        return ProviderReply(text="요약 결과", input_tokens=1000, output_tokens=200, stop_reason="end_turn")


def client(db, tmp_path, budget=20.0, keys=None):
    cfg = json.loads(json.dumps(DEFAULTS["llm"]))
    cfg["monthly_budget_usd"] = budget
    keys = {"ANTHROPIC_API_KEY": "sk-test"} if keys is None else keys
    return LLMClient(db, tmp_path / "logs", cfg, keys.get,
                     adapter_factories={"anthropic": FakeAdapter, "openai": FakeAdapter, "gemini": FakeAdapter},
                     now=lambda: datetime(2026, 12, 5, 10, 0, 0))


def test_requires_notice(db, tmp_path):
    c = client(db, tmp_path)
    with pytest.raises(NoticeNotAcknowledged):
        c.complete("summary", "s", "u")


def test_rejects_other_purposes(db, tmp_path):
    c = client(db, tmp_path)
    c.acknowledge_notice()
    with pytest.raises(PurposeNotAllowed):
        c.complete("chat", "s", "u")


def test_logs_request_and_cost(db, tmp_path):
    c = client(db, tmp_path)
    c.acknowledge_notice()
    r = c.complete("summary", "시스템", "본문")
    assert r.text == "요약 결과" and r.model == "claude-haiku-5-5"
    # haiku 5.5: $0.10/$0.50 per 1M → 1000*0.1/1e6 + 200*0.5/1e6
    assert r.cost_usd == pytest.approx(0.0002)
    log = json.loads((tmp_path / "logs" / "llm" / "2026-12-05" / f"{r.log_id}.json").read_text(encoding="utf-8"))
    assert log["request"]["user"] == "본문" and log["response"]["text"] == "요약 결과"
    assert db.execute("SELECT COUNT(*) FROM llm_log").fetchone()[0] == 1


def test_budget_exceeded(db, tmp_path):
    c = client(db, tmp_path, budget=0.0001)
    c.acknowledge_notice()
    with pytest.raises(BudgetExceeded):
        c.complete("summary", "s", "u" * 1000)


def test_no_key(db, tmp_path):
    c = client(db, tmp_path, keys={})
    c.acknowledge_notice()
    assert not c.available()
    with pytest.raises(LLMUnavailable):
        c.complete("summary", "s", "u")


def test_provider_switch_uses_provider_model(db, tmp_path):
    c = client(db, tmp_path, keys={"GEMINI_API_KEY": "g"})
    c.acknowledge_notice()
    r = c.complete("summary", "s", "u", provider="gemini")
    assert r.model == "gemini-3.1-flash-lite"
