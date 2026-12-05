"""웹 화면에서 돌리는 오래 걸리는 작업(새 의안 받기)과 연결 확인.

작업은 백그라운드 스레드 하나로만 돈다. 진행 상황은 메모리에 두고 화면이 몇 초마다 다시 읽는다.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class SyncJob:
    state: str = "idle"  # idle | running | done | error
    started: str | None = None
    finished: str | None = None
    lines: list[str] = field(default_factory=list)
    progress: dict[str, tuple[int, int]] = field(default_factory=dict)
    result: str = ""
    _thread: threading.Thread | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, msg: str) -> None:
        with self._lock:
            self.lines.append(f"{datetime.now():%H:%M:%S} {msg}")
            del self.lines[:-200]

    def prog(self, name: str, done: int, total: int) -> None:
        with self._lock:
            self.progress[name] = (done, total)

    def start(self, core, ages: list[int]) -> bool:
        if self.state == "running":
            return False
        self.state, self.lines, self.progress, self.result = "running", [], {}, ""
        self.started, self.finished = datetime.now().isoformat(timespec="seconds"), None

        def run() -> None:
            from ..bills.sync import sync_bills

            t0 = time.perf_counter()
            try:
                rep = sync_bills(core, ages, log=self.log, progress=self.prog)
                self.result = (f"법률안 {rep.bills:,}건 확인, 제안이유 신규 {rep.summaries_fetched:,}건, "
                               f"대안 연결 {rep.alt_links:,}건, 색인 {rep.indexed_docs:,}건 ({time.perf_counter() - t0:.0f}초)")
                if rep.stopped_reason:
                    self.result += f" — {rep.stopped_reason}"
                self.state = "done"
            except Exception as e:  # 화면에 원인을 보여 준다
                self.result = f"{type(e).__name__}: {e}"
                self.state = "error"
            finally:
                self.finished = datetime.now().isoformat(timespec="seconds")

        self._thread = threading.Thread(target=run, name="lawscope-sync", daemon=True)
        self._thread.start()
        return True


def check_connections(core) -> list[tuple[str, bool, str]]:
    """각 API를 캐시 없이 한 번씩 호출해 본다. (이름, 성공, 안내)."""
    out: list[tuple[str, bool, str]] = []
    try:
        from ..bills.sync import current_age

        n = core.assembly.total("TVBPMBILL11", {"AGE": str(current_age())}, max_age_s=0)
        out.append(("국회 열린국회정보", True, f"정상 (제{current_age()}대 법률안 {n:,}건)"))
    except Exception as e:
        out.append(("국회 열린국회정보", False, f"{e}"))
    try:
        data, _ = core.moleg._get("lawSearch.do", {"target": "law", "query": "공직선거법", "display": 1}, cache=False)
        ok = bool(data.get("LawSearch"))
        out.append(("법제처 국가법령정보", ok, "정상" if ok else f"예상과 다른 응답: {str(data)[:120]}"))
    except Exception as e:
        out.append(("법제처 국가법령정보", False, f"{e}"))
    provider = core.config.get("llm.provider")
    if core.llm.available(provider):
        out.append((f"LLM ({provider})", True, "키 있음 (비용이 들지 않도록 실제 호출은 하지 않음)"))
    else:
        out.append((f"LLM ({provider})", False, "키 없음 — 요약·설명 없이 검색·이력 기능은 동작"))
    return out


@dataclass
class ForeignJob:
    """해외 법령 검색(수 분)을 백그라운드에서 돌린다. 마지막 결과를 내보내기용으로 보관."""
    state: str = "idle"
    started: str | None = None
    finished: str | None = None
    progress: dict[str, tuple[int, int]] = field(default_factory=dict)
    result: object | None = None
    error: str = ""
    _thread: threading.Thread | None = None

    def start(self, core, plan, countries: list[str], tier1: bool) -> bool:
        if self.state == "running":
            return False
        self.state, self.progress, self.result, self.error = "running", {}, None, ""
        self.started, self.finished = datetime.now().isoformat(timespec="seconds"), None

        def run() -> None:
            from ..foreign.search import run as run_search

            try:
                self.result = run_search(core, plan, countries=countries, check_tier1=tier1,
                                         progress=lambda n, d, t: self.progress.__setitem__(n, (d, t)))
                self.state = "done"
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                self.state = "error"
            finally:
                self.finished = datetime.now().isoformat(timespec="seconds")

        self._thread = threading.Thread(target=run, name="lawscope-foreign", daemon=True)
        self._thread.start()
        return True
