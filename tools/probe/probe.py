"""LawScope 시험판: 사무용 PC 점검 (PLAN §3, 마일스톤 2).

확인 항목
  1) 이 프로그램이 실행되는가 (실행되면 통과)
  2) 국회 열린국회정보 API 접속
  3) 법제처 API 접속 — 'IP 주소 등록' 오류가 나는지
  4) CPU 임베딩 속도 (질의 1건, 문서 50건)
  5) 로컬 웹페이지(127.0.0.1)가 브라우저에서 열리는가
결과는 같은 폴더의 probe_report.txt 에 저장된다. 키 값은 보고서에 쓰지 않는다.
표준 라이브러리 + onnxruntime + tokenizers + numpy 만 쓴다.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LawScopeProbe/0.2"
REPORT: list[str] = []


def log(line: str = "") -> None:
    print(line, flush=True)
    REPORT.append(line)


def http_get(url: str, timeout: float = 20.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def check_system() -> None:
    log("[1] 실행 환경")
    log(f"    OS: {platform.platform()} ({platform.machine()})")
    if sys.platform == "darwin":
        import subprocess

        def sysctl(name: str) -> str:
            try:
                return subprocess.check_output(["sysctl", "-n", name], text=True).strip()
            except Exception:
                return ""

        log(f"    CPU: {sysctl('machdep.cpu.brand_string') or '확인 불가'} / 논리 코어 {os.cpu_count()}")
        mem = sysctl("hw.memsize")
        log(f"    메모리: 전체 {int(mem) / 2**30:.1f}GB" if mem.isdigit() else "    메모리: 확인 불가")
        log(f"    Python {sys.version.split()[0]} — 실행 통과")
        return
    log(f"    CPU: {platform.processor() or '확인 불가'} / 논리 코어 {os.cpu_count()}")
    try:
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong), ("c", ctypes.c_ulonglong),
                        ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]

        m = MEM()
        m.dwLength = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        log(f"    메모리: 전체 {m.ullTotalPhys / 2**30:.1f}GB, 사용 가능 {m.ullAvailPhys / 2**30:.1f}GB")
    except Exception:
        log("    메모리: 확인 불가")
    log(f"    Python {sys.version.split()[0]} — 실행 통과")


def check_assembly(key: str) -> None:
    log("[2] 국회 열린국회정보 API")
    if not key:
        log("    건너뜀(키 미입력)")
        return
    url = "https://open.assembly.go.kr/portal/openapi/TVBPMBILL11?" + urllib.parse.urlencode(
        {"KEY": key, "Type": "json", "pIndex": 1, "pSize": 1, "AGE": "22"})
    t = time.time()
    try:
        code, body = http_get(url)
    except Exception as e:
        log(f"    실패: 접속 오류 {type(e).__name__}: {e}")
        return
    ms = (time.time() - t) * 1000
    if code == 200 and '"INFO-000"' in body:
        log(f"    통과 ({ms:.0f}ms)")
    elif "ERROR-290" in body:
        log("    실패: 키가 유효하지 않음(ERROR-290)")
    else:
        log(f"    실패: HTTP {code}, 응답 앞부분: {body[:120]!r}")


def check_moleg(oc: str) -> None:
    log("[3] 법제처 Open API")
    if not oc:
        log("    건너뜀(OC 미입력)")
        return
    url = "https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(
        {"OC": oc, "target": "law", "type": "JSON", "query": "공직선거법"})
    try:
        code, body = http_get(url)
    except Exception as e:
        log(f"    실패: 접속 오류 {type(e).__name__}: {e}")
        return
    if "사용자 정보 검증에 실패" in body:
        log("    실패: '사용자 정보 검증 실패' — 이 PC(또는 사무실)의 공인 IP를 open.law.go.kr에 등록해야 함")
    elif code == 200 and "LawSearch" in body:
        log("    통과 (IP 등록 문제 없음)")
    else:
        log(f"    실패: HTTP {code}, 응답 앞부분: {body[:120]!r}")


def check_embedding() -> None:
    log("[4] CPU 임베딩 속도")
    model_dir = HERE / "model"
    if not (model_dir / "model.onnx").exists():
        log("    건너뜀(model 폴더 없음)")
        return
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except Exception as e:
        log(f"    실패: 라이브러리 로드 오류 {e}")
        return
    cfg = json.loads((model_dir / "lawscope_model.json").read_text(encoding="utf-8"))
    t0 = time.time()
    so = ort.SessionOptions()
    sess = ort.InferenceSession(str(model_dir / "model.onnx"), so, providers=["CPUExecutionProvider"])
    tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tok.enable_truncation(cfg.get("max_length", 512))
    tok.enable_padding()
    log(f"    모델 로드: {time.time() - t0:.1f}s ({cfg['name']})")
    names = [i.name for i in sess.get_inputs()]

    def encode(texts: list[str]) -> np.ndarray:
        enc = tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in names:
            feeds["token_type_ids"] = np.zeros_like(ids)
        out = sess.run(None, {k: v for k, v in feeds.items() if k in names})[0]
        if cfg.get("pooling") == "cls":
            v = out[:, 0]
        else:
            m = mask[..., None].astype(np.float32)
            v = (out * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    q = cfg.get("query_prefix", "") + "여성 비례대표후보 순번"
    encode([q])
    t = time.time()
    for _ in range(5):
        encode([q])
    log(f"    질의 1건 인코딩: 평균 {(time.time() - t) / 5:.2f}s")
    doc = ("현행법은 비례대표 국회의원 후보자를 추천하는 경우 그 후보자 중 100분의 50 이상을 여성으로 추천하되, "
           "그 후보자명부의 순위의 매 홀수에는 여성을 추천하도록 하고 있음. ") * 4
    t = time.time()
    for i in range(0, 50, 10):
        encode([doc] * 10)
    log(f"    문서 50건 인코딩: {time.time() - t:.1f}s ({50 / (time.time() - t):.1f}건/s)")


class _Handler(BaseHTTPRequestHandler):
    hit = threading.Event()

    def do_GET(self):  # noqa: N802
        body = ("<!doctype html><meta charset='utf-8'><title>LawScope 시험판</title>"
                "<h1>LawScope 시험판이 이 PC에서 웹페이지를 열 수 있습니다.</h1>"
                "<p>이 창을 닫고 검은 창으로 돌아가세요.</p>").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)
        _Handler.hit.set()

    def log_message(self, *a):
        pass


def check_browser() -> None:
    log("[5] 로컬 웹페이지")
    if os.environ.get("LAWSCOPE_PROBE_NO_BROWSER") == "1":
        log("    건너뜀(LAWSCOPE_PROBE_NO_BROWSER=1)")
        return
    try:
        srv = HTTPServer(("127.0.0.1", 0), _Handler)
    except Exception as e:
        log(f"    실패: 로컬 서버 시작 오류 {e}")
        return
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    webbrowser.open(f"http://127.0.0.1:{port}/")
    ok = _Handler.hit.wait(30)
    srv.shutdown()
    log("    통과 (브라우저가 페이지를 열었음)" if ok else "    실패: 30초 안에 브라우저가 페이지를 열지 못함")


def main() -> None:
    log("LawScope 사무용 PC 점검 " + time.strftime("%Y-%m-%d %H:%M"))
    log("키는 이 PC의 확인용으로만 쓰이고 보고서에는 기록되지 않습니다.\n")
    key = ask("국회 API 키를 붙여 넣으세요(없으면 Enter): ")
    oc = ask("법제처 OC를 입력하세요(없으면 Enter): ")
    log("")
    for f in (check_system, lambda: check_assembly(key), lambda: check_moleg(oc), check_embedding, check_browser):
        try:
            f()
        except Exception as e:
            log(f"    예외: {type(e).__name__}: {e}")
        log("")
    (HERE / "probe_report.txt").write_text("\n".join(REPORT), encoding="utf-8")
    log(f"보고서 저장: {HERE / 'probe_report.txt'}")
    ask("끝났습니다. Enter를 누르면 닫힙니다.")


if __name__ == "__main__":
    main()
