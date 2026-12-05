from datetime import date

from lawscope.collectors._util import as_list, norm_prom_no, parse_date
from lawscope.core.store import get_meta, set_meta


def test_schema_and_extensions(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table')")}
    for t in ("bills", "chunks", "chunks_fts", "llm_log", "run_log", "http_cache", "law_versions"):
        assert t in tables
    assert db.execute("SELECT vec_version()").fetchone()[0].startswith("v0.1")
    set_meta(db, "k", "v")
    assert get_meta(db, "k") == "v"


def test_parse_date_formats():
    assert parse_date("2026-12-04") == date(2026, 12, 4)
    assert parse_date("2026.12.04") == date(2026, 12, 4)
    assert parse_date("19940316") == date(1994, 3, 16)
    assert parse_date("2024. 5. 30.") == date(2024, 5, 30)
    assert parse_date("") is None
    assert parse_date(None) is None
    assert parse_date("2026-13-40") is None


def test_prom_no_normalization_matches_both_sources():
    # 국회 PROM_NO "4462" ↔ 법제처 공포번호 "04462"
    assert norm_prom_no("04739") == norm_prom_no("4739") == 4739
    assert norm_prom_no("제4739호") == 4739
    assert norm_prom_no(None) is None


def test_as_list():
    assert as_list(None) == []
    assert as_list({"a": 1}) == [{"a": 1}]
    assert as_list([1, 2]) == [1, 2]


def test_connection_is_thread_safe(tmp_path):
    """여러 스레드가 연결 하나로 동시에 읽고 써도 오류가 나지 않는다(웹 요약 스레드 회귀 방지)."""
    from concurrent.futures import ThreadPoolExecutor

    from lawscope.core.store import open_db

    conn = open_db(tmp_path / "t.sqlite")
    conn.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t(k, v) VALUES(?, ?)", [(i, str(i)) for i in range(200)])
    conn.commit()

    def work(i):
        for _ in range(50):
            assert conn.execute("SELECT v FROM t WHERE k=?", (i % 200,)).fetchone()[0] == str(i % 200)
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (f"k{i}", "x"))
            conn.commit()
        return True

    with ThreadPoolExecutor(max_workers=8) as ex:
        assert all(ex.map(work, range(16)))
    rows = conn.execute("SELECT k FROM t ORDER BY k LIMIT 3")
    assert [r[0] for r in rows] == [0, 1, 2] and rows.fetchone() is None
