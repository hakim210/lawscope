"""Lexifina global-law 호스팅 MCP 서버 클라이언트 (PLAN_M3 v0.2).

- 서버: https://global-law.lexifina.com/mcp (Streamable HTTP, JSON-RPC 2.0), 키 없음
- 한도: IP당 분당 60회·하루 10,000회, **한 번에 하나씩** → 전역 잠금으로 순차 호출
- 응답은 foreign_cache 테이블에 캐시(기본 7일). 같은 질의를 다시 하면 서버를 부르지 않는다.
- 법령 텍스트는 global-law가 각국 공식 출처에서 만든 사본이다. 결과에는 응답의 공식 출처 링크와
  "언제까지의 자료인지"를 함께 보여 준다.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

import httpx

MCP_URL = "https://global-law.lexifina.com/mcp"
PROVIDER_LABEL = "Lexifina global-law (global-law.lexifina.com)"
USER_AGENT = "LawScope/0.3 (+https://github.com/hakim210/lawscope)"
_RATE = re.compile(r"retry in (\d+)\s*s", re.I)
_GLOBAL_LOCK = threading.Lock()  # 서버 요구: IP당 한 번에 하나씩


class GlobalLawError(RuntimeError):
    pass


@dataclass
class Provision:
    path: str
    text: str
    in_force: bool | None = None
    last_change_law: str | None = None
    last_change_date: str | None = None
    truncated: bool = False  # 응답 길이 제한으로 앞부분만 받음

    @property
    def act_path(self) -> str:
        return self.path.rsplit("/", 1)[0]


@dataclass
class ActHit:
    path: str
    title: str | None
    matching: int = 0
    best: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    query: str
    prefix: str
    lines: list[tuple[str, str]]  # (provision path, matching line)
    acts: list[ActHit]
    caveats: list[str]


class GlobalLawClient:
    def __init__(self, conn, *, db_lock=None, cache_days: float = 7.0, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, max_wait_s: float = 65.0):
        self.conn = conn
        self.db_lock = db_lock or threading.RLock()
        self.cache_s = cache_days * 86400
        self.sleep = sleep
        self.max_wait_s = max_wait_s
        self.http = httpx.Client(timeout=130, transport=transport,
                                 headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/event-stream",
                                          "Content-Type": "application/json"})
        self._id = 0
        self._initialized = False
        self.calls = 0  # 실제 서버 호출 수(캐시 제외)

    # ---- 저수준 ----
    def _post(self, method: str, params: dict) -> dict:
        self._id += 1
        r = self.http.post(MCP_URL, json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        if r.status_code == 429:
            raise _RateLimited(r.text)
        if r.status_code >= 400:
            raise GlobalLawError(f"global-law HTTP {r.status_code}: {r.text[:200]}")
        ct = r.headers.get("content-type", "")
        if "event-stream" in ct:
            data = [ln[5:].strip() for ln in r.text.splitlines() if ln.startswith("data:")]
            if not data:
                raise GlobalLawError("global-law: 빈 응답")
            return json.loads(data[-1])
        return r.json()

    def _ensure_init(self) -> None:
        if not self._initialized:
            self._post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "lawscope", "version": "0.3"}})
            self._initialized = True

    def call(self, tool: str, args: dict[str, Any], *, cache: bool = True) -> dict:
        """도구 호출 → result(dict: content, structuredContent). 캐시·순차·한도 대기 포함."""
        key = hashlib.sha256(json.dumps([tool, args], sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if cache:
            with self.db_lock:
                row = self.conn.execute("SELECT response_json, fetched_at FROM foreign_cache WHERE cache_key=?",
                                        (key,)).fetchone()
            if row and (datetime.now() - datetime.fromisoformat(row[1])).total_seconds() < self.cache_s:
                cached = json.loads(row[0])
                if cached.get("_timeout"):
                    raise GlobalLawError(f"global-law 도구 오류: {cached['_timeout']} (캐시된 결과)")
                return cached
        with _GLOBAL_LOCK:
            waited = 0.0
            while True:
                try:
                    self._ensure_init()
                    resp = self._post("tools/call", {"name": tool, "arguments": args})
                    self.calls += 1
                    break
                except _RateLimited as e:
                    m = _RATE.search(str(e))
                    wait = float(m.group(1)) + 1 if m else 15.0
                    if waited + wait > self.max_wait_s:
                        raise GlobalLawError("global-law 호출 한도에 걸렸습니다. 잠시 후 다시 시도하세요.") from e
                    self.sleep(wait)
                    waited += wait
                except httpx.HTTPError as e:
                    raise GlobalLawError(f"global-law 연결 실패: {type(e).__name__}: {e}") from e
        if "error" in resp:
            raise GlobalLawError(f"global-law 오류: {resp['error']}")
        result = resp.get("result", {})
        sc = result.get("structuredContent") or {}
        if isinstance(sc, dict) and sc.get("error"):
            if "rate limit" in str(sc.get("error")):
                raise GlobalLawError("global-law 호출 한도에 걸렸습니다. 잠시 후 다시 시도하세요.")
            raise GlobalLawError(f"global-law 오류: {sc.get('error')}")
        if result.get("isError"):
            text = (result.get("content") or [{}])[0].get("text", "")
            if cache and "longer than" in text:
                with self.db_lock:
                    self.conn.execute(
                        "INSERT OR REPLACE INTO foreign_cache(cache_key, tool, args_json, response_json, fetched_at) VALUES(?,?,?,?,?)",
                        (key, tool, json.dumps(args, ensure_ascii=False), json.dumps({"_timeout": text[:200]}, ensure_ascii=False),
                         datetime.now().isoformat(timespec="seconds")))
                    self.conn.commit()
            raise GlobalLawError(f"global-law 도구 오류: {text[:300]}")
        if cache:
            with self.db_lock:
                self.conn.execute(
                    "INSERT OR REPLACE INTO foreign_cache(cache_key, tool, args_json, response_json, fetched_at) VALUES(?,?,?,?,?)",
                    (key, tool, json.dumps(args, ensure_ascii=False), json.dumps(result, ensure_ascii=False),
                     datetime.now().isoformat(timespec="seconds")))
                self.conn.commit()
        return result

    # ---- 고수준 ----
    def search(self, query: str, prefix: str, max_results: int = 40) -> SearchResult:
        sc = self.call("search_law", {"query": query, "jurisdiction": prefix, "max_results": max_results})
        sc = sc.get("structuredContent") or {}
        lines = [(r["path"], r.get("text", "")) for r in sc.get("results") or [] if r.get("path", "").startswith(prefix)]
        acts = [ActHit(a["path"], a.get("title"), int(a.get("matching_provisions") or 0), a.get("best") or [])
                for a in sc.get("acts") or [] if a.get("path", "").startswith(prefix)]
        return SearchResult(query, prefix, lines, acts, _caveats(sc))

    def find_act(self, name: str, prefix: str) -> ActHit | None:
        """법령명(예: 'Bundeswahlgesetz', 'Canada Elections Act')으로 법령 폴더를 찾는다. 제목이 확인된 것만."""
        res = self.call("find_provision", {"query": name, "jurisdiction": prefix})
        sc = res.get("structuredContent") or {}
        rows = sc.get("results") or sc.get("rows") or sc.get("matches") or []
        for r in rows:
            if not isinstance(r, dict) or not str(r.get("path", "")).startswith(prefix):
                continue
            if r.get("kind") == "act":
                return ActHit(r["path"].rstrip("/"), r.get("title"))
            if r["path"].endswith("/index.md"):
                return ActHit(r["path"][: -len("/index.md")], r.get("title") or r.get("heading"))
        return None

    def find_act_by_citation(self, citation: str, prefix: str) -> ActHit | None:
        """인용 번호(예: '2024/1689')가 제목에 있는 법령. 개정 법령('amending …')은 제외."""
        num = re.search(r"\d{4}/\d+|\d+/\d{4}", citation or "")
        if not num:
            return None
        res = self.search(num.group(0), prefix, max_results=10)
        for a in res.acts:
            t = (a.title or "")
            head = t.split(num.group(0))[0].lower()
            if num.group(0) in t and "amending" not in head:
                return ActHit(a.path, a.title)
        return None

    def read(self, paths: list[str], max_chars: int = 100000, *, full: bool = False) -> tuple[list[Provision], list[str]]:
        """조문 여러 개를 읽는다(한 번에 최대 20개, 응답당 최대 max_chars자).

        full=False: 응답 하나에 다 안 들어간 조문은 앞부분만 받고(truncated), 아직 시작도 안 된 조문은 다음 묶음으로 넘긴다
        → 호출 수가 '전체 글자 수 / max_chars'를 넘지 않는다. full=True: 조문마다 끝까지 이어 읽는다(최종 선택된 조문용).
        """
        out: list[Provision] = []
        caveats: list[str] = []
        queue = list(dict.fromkeys(paths))
        while queue:
            batch, queue = queue[:20], queue[20:]
            if full and len(batch) > 1:
                queue = batch[1:] + queue
                batch = batch[:1]
            text_all, offset, meta = "", 0, {}
            while True:
                args = {"paths": batch, "max_chars": max_chars}
                if offset:
                    args["offset"] = offset
                sc = self.call("read_law", args).get("structuredContent") or {}
                if not meta:
                    meta = {pinfo["path"]: pinfo for pinfo in sc.get("provisions") or [] if isinstance(pinfo, dict)}
                    caveats += _caveats(sc)
                text_all += sc.get("text") or ""
                part = sc.get("text_part") or {}
                if isinstance(part, str):
                    m = re.search(r"'next_offset': (\d+)", part)
                    nxt = int(m.group(1)) if m else None
                else:
                    nxt = part.get("next_offset")
                if not nxt or not full:
                    break
                offset = nxt
            parts = split_read_text(text_all)
            seen = list(parts)
            cut = bool(nxt) and not full
            for i, path in enumerate(seen):
                pm = meta.get(path, {})
                lc = pm.get("last_change") or {}
                out.append(Provision(path, parts[path], pm.get("in_force"), lc.get("law"), lc.get("in_force"),
                                     truncated=cut and i == len(seen) - 1))
            if cut:  # 시작하지 못한 조문은 다음 묶음으로
                queue = [x for x in batch if x not in parts] + queue
        return out, sorted(set(caveats))

    def list_folder(self, folder: str, limit: int = 2000) -> tuple[list[tuple[str, str]], str | None]:
        """폴더(법령) 안의 조문 (경로, 제목) 목록(하위 폴더까지)과, 응답에서 읽을 수 있으면 법령 제목."""
        out: list[tuple[str, str]] = []
        title: str | None = None
        todo = [folder]
        while todo and len(out) < limit:
            cur = todo.pop(0)
            offset = 0
            while len(out) < limit:
                args = {"path": cur}
                if offset:
                    args["offset"] = offset
                sc = self.call("list_provisions", args).get("structuredContent") or {}
                rows = sc.get("provisions") or []
                for r in rows:
                    if isinstance(r, dict) and r.get("path"):
                        if r["path"].endswith("/index.md"):
                            title = title or r.get("heading")
                            continue
                        out.append((r["path"], r.get("heading") or ""))
                for f in sc.get("folders") or []:
                    if isinstance(f, dict) and f.get("folder"):
                        first = f.get("first") or {}
                        if not title and first.get("kind") == "law" and first.get("law"):
                            title = first["law"]  # 영국: 법령 폴더의 첫 법률 = 그 법령
                        if offset == 0:
                            todo.append(f["folder"])
                if cur == folder and offset == 0 and not rows and sc.get("folders"):
                    top = self.call("read_law", {"path": folder, "include_text": False}).get("structuredContent") or {}
                    for pinfo in top.get("provisions") or []:
                        pth = pinfo.get("path") if isinstance(pinfo, dict) else None
                        if pth and pth.rsplit("/", 1)[0] == folder and not pth.endswith("/index.md"):
                            out.append((pth, ""))
                nxt = (sc.get("page") or {}).get("next_offset")
                if not nxt or not rows:
                    break
                offset = nxt
        return out, title


class _RateLimited(Exception):
    pass


_HEAD = re.compile(r"^=== (\S+) \((.*?)\) ===$", re.M)


_FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)


def strip_front_matter(body: str) -> str:
    """일부 코퍼스(영국 등)는 본문 앞에 'title: … / heading: …' 메타 블록(---)이 있다 → 본문만 남긴다."""
    m = _FRONT.match(body)
    if not m:
        return body
    heading = re.search(r"^heading:\s*(.+)$", m.group(0), re.M)
    rest = body[m.end():].lstrip()
    if heading and not rest.startswith("#"):
        rest = f"# {heading.group(1).strip()}\n\n" + rest
    return rest


def split_read_text(text: str) -> dict[str, str]:
    """read_law 여러 조문 응답 텍스트를 조문별로 나눈다('=== <path> (...) ===' 줄 기준)."""
    out: dict[str, str] = {}
    marks = list(_HEAD.finditer(text))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out[m.group(1)] = strip_front_matter(text[m.end():end].strip())
    return out


def _caveats(sc: dict) -> list[str]:
    cv = sc.get("caveats") or []
    if isinstance(cv, str):
        return [cv]
    return [c if isinstance(c, str) else json.dumps(c, ensure_ascii=False) for c in cv]
