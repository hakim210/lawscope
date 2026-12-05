"""SQLite 저장소: 연결, sqlite-vec 로딩, 스키마 마이그레이션 (PLAN §5)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import sqlite_vec

SCHEMA_VERSION = 4

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS http_cache(
  url_key TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  endpoint TEXT NOT NULL,
  params_json TEXT NOT NULL,
  status_code INTEGER,
  fetched_at TEXT NOT NULL,
  body_path TEXT NOT NULL,
  sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state(
  provider TEXT NOT NULL, scope TEXT NOT NULL, last_value TEXT, updated_at TEXT,
  PRIMARY KEY(provider, scope)
);

CREATE TABLE IF NOT EXISTS call_counter(
  provider TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(provider, day)
);

CREATE TABLE IF NOT EXISTS bills(
  bill_id TEXT PRIMARY KEY, bill_no TEXT, age INTEGER, name TEXT,
  proposer_kind TEXT, proposer_text TEXT, rep_proposer TEXT, co_proposer_count INTEGER,
  propose_date TEXT, committee TEXT,
  cmt_result TEXT, cmt_date TEXT, law_result TEXT, law_date TEXT,
  plenary_result TEXT, plenary_date TEXT,
  prom_date TEXT, prom_no TEXT, prom_law_name TEXT,
  pass_gubun TEXT, proc_stage_cd TEXT, link_url TEXT,
  raw_json TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_bills_no ON bills(bill_no);
CREATE INDEX IF NOT EXISTS ix_bills_age ON bills(age);
CREATE INDEX IF NOT EXISTS ix_bills_prom ON bills(prom_no, prom_date);

CREATE TABLE IF NOT EXISTS bill_summaries(bill_no TEXT PRIMARY KEY, text TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS bill_alt_links(
  orig_bill_id TEXT NOT NULL, alt_bill_id TEXT NOT NULL, source TEXT,
  PRIMARY KEY(orig_bill_id, alt_bill_id)
);
CREATE TABLE IF NOT EXISTS bill_llm_summary(
  bill_no TEXT PRIMARY KEY, provider TEXT, model TEXT, summary TEXT, created_at TEXT, prompt_hash TEXT
);

CREATE TABLE IF NOT EXISTS documents(
  doc_type TEXT NOT NULL, doc_key TEXT NOT NULL, grp INTEGER, day INTEGER, text TEXT NOT NULL, indexed_at TEXT,
  PRIMARY KEY(doc_type, doc_key)
);
CREATE TABLE IF NOT EXISTS chunks(
  chunk_id INTEGER PRIMARY KEY,
  doc_type TEXT NOT NULL, doc_key TEXT NOT NULL, chunk_index INTEGER NOT NULL,
  sent_start INTEGER NOT NULL, sent_end INTEGER NOT NULL,
  text TEXT NOT NULL, tokens_ko TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_type, doc_key);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  tokens_ko, content='chunks', content_rowid='chunk_id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, tokens_ko) VALUES (new.chunk_id, new.tokens_ko);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, tokens_ko) VALUES('delete', old.chunk_id, old.tokens_ko);
END;

CREATE TABLE IF NOT EXISTS law_versions(
  mst TEXT PRIMARY KEY, law_id TEXT NOT NULL, law_name TEXT, prom_date TEXT, prom_no TEXT,
  eff_date TEXT, rev_kind TEXT, raw_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_lawver_law ON law_versions(law_id);
CREATE TABLE IF NOT EXISTS law_articles(
  mst TEXT NOT NULL, jo_code TEXT NOT NULL, article_no TEXT, branch_no TEXT, title TEXT,
  text_norm TEXT, raw_json TEXT, PRIMARY KEY(mst, jo_code)
);
CREATE TABLE IF NOT EXISTS law_lineage(
  predecessor_law_id TEXT NOT NULL, successor_law_id TEXT NOT NULL,
  link_prom_no TEXT, basis TEXT, confirmed INTEGER DEFAULT 0,
  PRIMARY KEY(predecessor_law_id, successor_law_id)
);

CREATE TABLE IF NOT EXISTS translations(
  text_sha256 TEXT NOT NULL, target_lang TEXT NOT NULL, provider TEXT, model TEXT,
  text_out TEXT, created_at TEXT, PRIMARY KEY(text_sha256, target_lang)
);

CREATE TABLE IF NOT EXISTS llm_log(
  id TEXT PRIMARY KEY, ts TEXT NOT NULL, month TEXT NOT NULL, provider TEXT, model TEXT,
  purpose TEXT, input_chars INTEGER, output_chars INTEGER,
  input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, ok INTEGER, request_path TEXT
);
CREATE INDEX IF NOT EXISTS ix_llm_month ON llm_log(month);

CREATE TABLE IF NOT EXISTS run_log(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, module TEXT, command TEXT,
  duration_s REAL, ok INTEGER, details_json TEXT
);
"""


_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS bill_subcmt(
  bill_id TEXT PRIMARY KEY, committee TEXT, sub_committee TEXT,
  submit_dt TEXT, present_dt TEXT, proc_dt TEXT, result TEXT
);
CREATE TABLE IF NOT EXISTS bill_co_proposers(bill_id TEXT PRIMARY KEY, names TEXT, count INTEGER);
"""


_SCHEMA_V3 = """
ALTER TABLE law_versions ADD COLUMN amending_law TEXT;
ALTER TABLE law_versions ADD COLUMN articles_fetched_at TEXT;
ALTER TABLE law_articles ADD COLUMN seq INTEGER;
ALTER TABLE law_articles ADD COLUMN kind TEXT;
CREATE INDEX IF NOT EXISTS ix_lawart_mst ON law_articles(mst, seq);
CREATE TABLE IF NOT EXISTS history_llm(
  cache_key TEXT PRIMARY KEY, provider TEXT, model TEXT, text TEXT, created_at TEXT
);
"""


_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS foreign_cache(
  cache_key TEXT PRIMARY KEY, tool TEXT NOT NULL, args_json TEXT NOT NULL, response_json TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_cache(
  cache_key TEXT PRIMARY KEY, purpose TEXT, provider TEXT, model TEXT, text TEXT, created_at TEXT
);
"""


class _Rows:
    """미리 다 읽어 둔 결과(커서 대용): fetchone/fetchall/fetchmany/반복, lastrowid/rowcount/description."""

    def __init__(self, rows: list, lastrowid, rowcount, description):
        self._rows, self._i = rows, 0
        self.lastrowid, self.rowcount, self.description = lastrowid, rowcount, description

    def fetchone(self):
        if self._i >= len(self._rows):
            return None
        self._i += 1
        return self._rows[self._i - 1]

    def fetchmany(self, size: int = 1):
        out = self._rows[self._i:self._i + size]
        self._i += len(out)
        return out

    def fetchall(self):
        out = self._rows[self._i:]
        self._i = len(self._rows)
        return out

    def __iter__(self):
        while (r := self.fetchone()) is not None:
            yield r


class SafeConnection(sqlite3.Connection):
    """여러 스레드(웹 요청, 요약·번역 작업, 새 의안 받기)가 연결 하나를 같이 써도 안전하도록,
    execute마다 내부 잠금을 잡고 결과를 그 안에서 모두 읽어 돌려준다.
    (잠금 없이 동시에 쓰면 'InterfaceError: bad parameter or other API misuse'가 난다)"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lock = threading.RLock()

    def execute(self, sql, parameters=(), /):
        with self._lock:
            cur = super().execute(sql, parameters)
            rows = cur.fetchall() if cur.description else []
            return _Rows(rows, cur.lastrowid, cur.rowcount, cur.description)

    def executemany(self, sql, seq_of_parameters, /):
        with self._lock:
            cur = super().executemany(sql, seq_of_parameters)
            return _Rows([], cur.lastrowid, cur.rowcount, None)

    def executescript(self, sql_script, /):
        with self._lock:
            return super().executescript(sql_script)

    def commit(self):
        with self._lock:
            super().commit()

    def rollback(self):
        with self._lock:
            super().rollback()


def connect(path: str | Path | None) -> sqlite3.Connection:
    """DB 연결을 열고 sqlite-vec를 로드한다. path=None이면 메모리 DB."""
    target = ":memory:" if path is None else str(path)
    if path is not None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, check_same_thread=False, factory=SafeConnection)
    conn.row_factory = sqlite3.Row
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    except (AttributeError, sqlite3.OperationalError) as e:
        raise RuntimeError(
            "이 Python의 SQLite가 확장(sqlite-vec) 불러오기를 지원하지 않아 검색 색인을 열 수 없습니다. "
            f"꾸러미를 만든 사람에게 이 문구를 알려 주세요. ({type(e).__name__}: {e})") from e
    conn.execute("PRAGMA journal_mode=WAL" if path is not None else "PRAGMA journal_mode=MEMORY")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current < 1:
        conn.executescript(_SCHEMA_V1)
    if current < 2:
        conn.executescript(_SCHEMA_V2)
    if current < 3:
        conn.executescript(_SCHEMA_V3)
    if current < 4:
        conn.executescript(_SCHEMA_V4)
    if current < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()


def open_db(path: str | Path | None) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()
