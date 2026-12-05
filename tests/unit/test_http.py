import httpx
import pytest

from lawscope.core.http import HttpClient


def make(db, tmp_path, handler, **kw):
    return HttpClient(db, tmp_path / "raw", transport=httpx.MockTransport(handler),
                      min_interval_s={"default": 0.0}, sleep=lambda s: None, **kw)


def test_cache_hit_and_secret_stripped(db, tmp_path):
    calls = []

    def handler(req: httpx.Request):
        calls.append(str(req.url))
        return httpx.Response(200, json={"ok": True})

    c = make(db, tmp_path, handler)
    r1 = c.fetch("assembly", "https://x.test/api", {"KEY": "SECRET123", "AGE": "22"})
    r2 = c.fetch("assembly", "https://x.test/api", {"KEY": "OTHERKEY", "AGE": "22"})
    assert len(calls) == 1  # 키가 달라도 같은 캐시 키
    assert r2.from_cache and not r1.from_cache
    assert "KEY" not in r1.source.params and r1.source.params == {"AGE": "22"}
    row = db.execute("SELECT params_json FROM http_cache").fetchone()
    assert "SECRET" not in row[0]
    assert r1.json() == {"ok": True}
    assert c.calls_today("assembly") == 1


def test_retry_on_5xx_then_success(db, tmp_path):
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(503) if n["i"] < 3 else httpx.Response(200, text="done")

    c = make(db, tmp_path, handler)
    r = c.fetch("moleg", "https://x.test/a", {})
    assert r.text == "done" and n["i"] == 3


def test_retry_gives_up(db, tmp_path):
    c = make(db, tmp_path, lambda req: httpx.Response(500), max_retries=2)
    with pytest.raises(Exception):
        c.fetch("moleg", "https://x.test/a", {})


def test_cache_if_false_not_cached(db, tmp_path):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, json={"RESULT": {"CODE": "ERROR-337"}})

    c = make(db, tmp_path, handler)
    c.fetch("assembly", "https://x.test/a", {}, cache_if=lambda r: False)
    c.fetch("assembly", "https://x.test/a", {}, cache_if=lambda r: False)
    assert len(calls) == 2


def test_browser_user_agent_sent(db, tmp_path):
    seen = {}

    def handler(req):
        seen["ua"] = req.headers.get("user-agent")
        return httpx.Response(200, text="x")

    make(db, tmp_path, handler).fetch("assembly", "https://x.test/a", {}, cache=False)
    assert seen["ua"].startswith("Mozilla/5.0")
