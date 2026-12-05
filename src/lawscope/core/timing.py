"""모듈별 소요 시간 기록 (PROMPT §3.2, §8). 10분 초과는 실패로 표시."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

LIMIT_S = 600.0  # 10분


@contextmanager
def timed(conn: sqlite3.Connection, module: str, command: str, details: dict | None = None) -> Iterator[dict]:
    info: dict = dict(details or {})
    t0 = time.perf_counter()
    ok = True
    try:
        yield info
    except Exception:
        ok = False
        raise
    finally:
        dur = time.perf_counter() - t0
        info["over_limit"] = dur > LIMIT_S
        conn.execute(
            "INSERT INTO run_log(ts, module, command, duration_s, ok, details_json) VALUES(?,?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), module, command, round(dur, 3),
             int(ok and dur <= LIMIT_S), json.dumps(info, ensure_ascii=False, default=str)),
        )
        conn.commit()
        info["duration_s"] = dur
