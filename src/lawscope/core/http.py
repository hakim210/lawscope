"""외부 API 호출 공통: 캐시, 원본 보관, 재시도, 호출 간격, 출처 기록 (PLAN §6.1).

- 인증키 등 비밀 인자는 캐시 키·로그·Source.params에서 제거한다.
- 원본 응답은 data/raw/<provider>/<yyyy-mm>/<sha256>.gz 로 그대로 보관한다.
- 캐시 여부는 호출자가 `cache_if`로 판단한다(예: 국회 API의 ERROR-337 응답은 캐시하지 않음).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
from tenacity import (
    RetryError,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .models import Source

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 LawScope/0.2"
)

DEFAULT_SECRET_PARAMS = frozenset({"KEY", "Key", "key", "OC", "api_key", "apikey", "serviceKey"})


class RetryableStatus(Exception):
    def __init__(self, status_code: int):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


@dataclass
class FetchResult:
    status_code: int
    content: bytes
    source: Source
    from_cache: bool

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8-sig"))


def _public_params(params: dict[str, Any], secrets: Iterable[str]) -> dict[str, Any]:
    secret_set = set(secrets)
    return {k: v for k, v in sorted(params.items()) if k not in secret_set and v is not None}


def cache_key(provider: str, url: str, public_params: dict[str, Any]) -> str:
    blob = json.dumps([provider, url, public_params], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class HttpClient:
    def __init__(
        self,
        conn,
        raw_dir: Path,
        *,
        timeout_s: float = 30.0,
        max_retries: int = 5,
        min_interval_s: dict[str, float] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        db_lock: threading.RLock | None = None,
    ):
        self.conn = conn
        self.raw_dir = Path(raw_dir)
        self.max_retries = max_retries
        self.min_interval_s = min_interval_s or {"default": 0.2}
        self._last_call: dict[str, float] = {}
        self._lock = threading.Lock()
        self._db_lock = db_lock or threading.RLock()
        self._sleep = sleep
        self.client = httpx.Client(timeout=timeout_s, transport=transport, follow_redirects=True)

    # ---- 호출 간격 ----
    def _throttle(self, provider: str) -> None:
        interval = self.min_interval_s.get(provider, self.min_interval_s.get("default", 0.0))
        with self._lock:
            now = time.monotonic()
            wait = self._last_call.get(provider, 0.0) + interval - now
            if wait > 0:
                self._sleep(wait)
            self._last_call[provider] = time.monotonic()

    # ---- 캐시 ----
    def _cache_lookup(self, key: str, max_age_s: float | None) -> tuple[bytes, Source, int] | None:
        with self._db_lock:
            row = self.conn.execute(
                "SELECT provider, endpoint, params_json, status_code, fetched_at, body_path FROM http_cache WHERE url_key=?",
                (key,),
            ).fetchone()
        if not row:
            return None
        fetched_at = datetime.fromisoformat(row["fetched_at"])
        if max_age_s is not None and (datetime.now() - fetched_at).total_seconds() > max_age_s:
            return None
        path = Path(row["body_path"])
        if not path.exists():
            return None
        content = gzip.decompress(path.read_bytes())
        src = Source(
            provider=row["provider"],
            endpoint=row["endpoint"],
            params=json.loads(row["params_json"]),
            fetched_at=fetched_at,
            raw_ref=str(path),
        )
        return content, src, row["status_code"]

    def _store(self, key: str, provider: str, endpoint: str, params: dict, status: int, content: bytes, fetched_at: datetime) -> str:
        sha = hashlib.sha256(content).hexdigest()
        folder = self.raw_dir / provider / fetched_at.strftime("%Y-%m")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{sha}.gz"
        if not path.exists():
            path.write_bytes(gzip.compress(content))
        with self._db_lock:
            self.conn.execute(
                """INSERT INTO http_cache(url_key, provider, endpoint, params_json, status_code, fetched_at, body_path, sha256)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(url_key) DO UPDATE SET status_code=excluded.status_code, fetched_at=excluded.fetched_at,
                     body_path=excluded.body_path, sha256=excluded.sha256""",
                (key, provider, endpoint, json.dumps(params, ensure_ascii=False), status, fetched_at.isoformat(), str(path), sha),
            )
            self.conn.commit()
        return str(path)

    def invalidate(self, provider: str, url: str, params: dict[str, Any], secret_params: Iterable[str] = DEFAULT_SECRET_PARAMS) -> None:
        key = cache_key(provider, url, _public_params(params, secret_params))
        with self._db_lock:
            self.conn.execute("DELETE FROM http_cache WHERE url_key=?", (key,))
            self.conn.commit()

    def _count_call(self, provider: str) -> None:
        day = datetime.now().strftime("%Y-%m-%d")
        with self._db_lock:
            self.conn.execute(
                """INSERT INTO call_counter(provider, day, count) VALUES(?,?,1)
                   ON CONFLICT(provider, day) DO UPDATE SET count=count+1""",
                (provider, day),
            )
            self.conn.commit()

    def calls_today(self, provider: str) -> int:
        day = datetime.now().strftime("%Y-%m-%d")
        with self._db_lock:
            row = self.conn.execute("SELECT count FROM call_counter WHERE provider=? AND day=?", (provider, day)).fetchone()
        return row[0] if row else 0

    # ---- 호출 ----
    def fetch(
        self,
        provider: str,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        endpoint: str | None = None,
        secret_params: Iterable[str] = DEFAULT_SECRET_PARAMS,
        headers: dict[str, str] | None = None,
        cache: bool = True,
        max_age_s: float | None = None,
        cache_if: Callable[[FetchResult], bool] | None = None,
        retry_statuses: Iterable[int] = (429, 500, 502, 503, 504),
    ) -> FetchResult:
        params = params or {}
        public = _public_params(params, secret_params)
        endpoint = endpoint or url
        key = cache_key(provider, url, public)

        if cache:
            hit = self._cache_lookup(key, max_age_s)
            if hit:
                content, src, status = hit
                return FetchResult(status_code=status, content=content, source=src, from_cache=True)

        retry_set = set(retry_statuses)
        hdrs = {"User-Agent": BROWSER_UA}
        if headers:
            hdrs.update(headers)

        def _do() -> httpx.Response:
            self._throttle(provider)
            self._count_call(provider)
            resp = self.client.get(url, params={k: v for k, v in params.items() if v is not None}, headers=hdrs)
            if resp.status_code in retry_set:
                raise RetryableStatus(resp.status_code)
            return resp

        def _retryable(exc: BaseException) -> bool:
            return isinstance(exc, (RetryableStatus, httpx.TransportError))

        try:
            resp = None
            for attempt in Retrying(
                stop=stop_after_attempt(self.max_retries),
                wait=wait_exponential(multiplier=0.5, max=20),
                retry=retry_if_exception(_retryable),
                sleep=self._sleep,
                reraise=True,
            ):
                with attempt:
                    resp = _do()
        except RetryError as e:  # pragma: no cover - reraise=True 이므로 보통 도달 안 함
            raise e.last_attempt.exception()  # type: ignore[misc]

        assert resp is not None
        fetched_at = datetime.now()
        src = Source(provider=provider, endpoint=endpoint, params=public, fetched_at=fetched_at)
        result = FetchResult(status_code=resp.status_code, content=resp.content, source=src, from_cache=False)
        if cache and resp.status_code == 200 and (cache_if is None or cache_if(result)):
            result.source.raw_ref = self._store(key, provider, endpoint, public, resp.status_code, resp.content, fetched_at)
        return result

    def close(self) -> None:
        self.client.close()
