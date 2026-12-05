"""LawScope 시연 영상 만들기 (약 5분, 화면 자막, 소리 없음).

실제 LawScope 웹 화면을 Chrome으로 자동 조작해 녹화한다. 가짜 화면은 쓰지 않는다.
1) 준비 단계: 같은 시나리오를 한 번 녹화 없이 실행해 검색·요약·번역 결과를 저장(캐시)해 둔다.
2) 녹화 단계: 저장된 결과를 쓰므로 대부분 바로 나온다. 남는 대기 구간은 영상에서 빨리 감고, 자막으로 알린다.
3) MP4로 변환: dist/LawScope_데모.mp4

필요: pip install -e ".[demo]" (playwright, imageio-ffmpeg), PC에 Chrome 설치, 키·LLM 고지 확인이 된 개발 환경.
설정 화면의 키 값은 영상에서 흐리게 가린다.

사용: python tools/demo_video.py            (준비 + 녹화 + 변환)
      python tools/demo_video.py --skip-warmup
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
W, H = 1600, 900
HOLD = 1.6  # 자막을 읽기 편하도록 멈춤 시간 배율(영상 길이 약 4분 30초~5분)
M3_SUBTOPICS = ["자격 요건", "선출 방식", "임기", "권한 및 직무"]

M1_QUERY = "여성 비례대표후보 순번"
M2_LAW, M2_KEYWORD = "공직선거법", "투표구선거관리위원회"
M3_QUERY = "선거관리기관의 장에 대한 규정: 자격, 선출 방식, 임기, 권한"

OVERLAY_JS = r"""
(() => {
  const css = `
  #__cap{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);max-width:86%;z-index:2147483647;
    background:rgba(20,24,33,.88);color:#fff;font:600 25px/1.45 'Malgun Gothic','Apple SD Gothic Neo',sans-serif;
    padding:14px 26px;border-radius:12px;box-shadow:0 6px 24px rgba(0,0,0,.35);display:none;text-align:center}
  #__cap small{display:block;font-weight:400;font-size:19px;color:#cfd6e4;margin-top:4px}
  #__title{position:fixed;inset:0;z-index:2147483646;display:none;align-items:center;justify-content:center;
    background:linear-gradient(135deg,#13294b,#1f4e8c);color:#fff;font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;text-align:center}
  #__title h1{font-size:64px;margin:0 0 18px} #__title p{font-size:28px;margin:8px 0;color:#dfe7f5}
  #__title .pill{display:inline-block;margin:10px 8px;padding:10px 22px;border-radius:999px;background:rgba(255,255,255,.14);font-size:26px}
  #__dot{position:fixed;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;background:rgba(255,196,0,.55);
    border:2px solid rgba(255,160,0,.9);z-index:2147483647;pointer-events:none;transition:transform .08s;left:-100px;top:-100px}
  .__hl{outline:4px solid #ffb300 !important;outline-offset:3px;border-radius:4px;transition:outline .2s}`;
  const add = () => {
    if (document.getElementById('__cap')) return;
    const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
    for (const id of ['__cap','__title','__dot']) { const d = document.createElement('div'); d.id = id; document.body.appendChild(d); }
    document.addEventListener('mousemove', e => { const d = document.getElementById('__dot'); d.style.left = e.clientX+'px'; d.style.top = e.clientY+'px'; });
    document.addEventListener('mousedown', () => { document.getElementById('__dot').style.transform='scale(.7)'; });
    document.addEventListener('mouseup', () => { document.getElementById('__dot').style.transform='scale(1)'; });
  };
  window.__cap = (t, sub) => { add(); const c = document.getElementById('__cap'); c.innerHTML = t + (sub ? '<small>'+sub+'</small>' : ''); c.style.display = t ? 'block' : 'none'; };
  window.__title = (html) => { add(); const d = document.getElementById('__title'); d.innerHTML = html; d.style.display = html ? 'flex' : 'none'; };
  window.__hl = (sel, on) => { document.querySelectorAll('.__hl').forEach(e => e.classList.remove('__hl')); if (on && sel) { const e = document.querySelector(sel); if (e) e.classList.add('__hl'); } };
  if (document.readyState !== 'loading') add(); else document.addEventListener('DOMContentLoaded', add);
})();
"""


def start_server():
    import uvicorn

    from lawscope.core.app import make_app
    from lawscope.web.app import create_app

    os.environ.setdefault("OTEL_SDK_DISABLED", "true")
    server = uvicorn.Server(uvicorn.Config(create_app(make_app(ROOT)), host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    import httpx

    for _ in range(120):
        try:
            if httpx.get(BASE + "/settings", timeout=2).status_code == 200:
                return server
        except Exception:
            time.sleep(1)
    raise SystemExit("웹 서버가 시작되지 않았습니다")


class Director:
    """장면 진행. rec=False(준비 단계)면 자막·멈춤 없이 같은 조작만 한다."""

    def __init__(self, page, rec: bool):
        self.page, self.rec = page, rec
        self.t0 = time.monotonic()
        self.fast: list[tuple[float, float]] = []  # 영상에서 빨리 감을 구간(초)

    def now(self) -> float:
        return time.monotonic() - self.t0

    def pause(self, s: float):
        if self.rec:
            self.page.wait_for_timeout(int(s * HOLD * 1000))

    def cap(self, text: str, sub: str = "", hold: float = 0):
        if self.rec:
            self.page.evaluate("([t, s]) => window.__cap(t, s)", [text, sub])
            self.pause(hold)

    def title(self, html: str, hold: float):
        if self.rec:
            self.page.evaluate("h => window.__title(h)", html)
            self.pause(hold)
            self.page.evaluate("() => window.__title('')")

    def hl(self, selector: str | None, hold: float = 0):
        if self.rec:
            self.page.evaluate("([s]) => window.__hl(s, true)", [selector])
            self.pause(hold)
            self.page.evaluate("() => window.__hl(null, false)")

    def hl_loc(self, locator, hold: float = 0):
        """Playwright 로케이터로 찾은 요소를 강조."""
        if self.rec and locator.count():
            locator.first.evaluate("e => e.classList.add('__hl')")
            self.pause(hold)
            locator.first.evaluate("e => e.classList.remove('__hl')")

    def move_to(self, locator):
        box = locator.bounding_box()
        if box and self.rec:
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=18)

    def click(self, locator):
        self.move_to(locator)
        locator.click()

    def type(self, locator, text: str):
        self.move_to(locator)
        locator.click()
        locator.fill("")
        locator.type(text, delay=70 if self.rec else 0)

    def scroll_to(self, locator, hold: float = 0):
        locator.scroll_into_view_if_needed()
        if self.rec:
            self.page.evaluate("() => window.scrollBy({top: -140, behavior: 'instant'})")
            self.pause(hold)

    def wheel(self, dy: int, hold: float = 0.8):
        if self.rec:
            for _ in range(max(1, abs(dy) // 120)):
                self.page.mouse.wheel(0, 120 if dy > 0 else -120)
                self.page.wait_for_timeout(60)
            self.pause(hold)

    def waiting(self, fn):
        """오래 걸리는 동작: 영상에서는 빨리 감는다."""
        a = self.now()
        fn()
        b = self.now()
        if self.rec and b - a > 3:
            self.fast.append((a + 1.0, b - 0.5))


def scenario(d: Director):
    page = d.page
    page.goto(BASE + "/")
    d.title("<div><h1>LawScope</h1><p>의안·법령 통합 조사 도구 (데모)</p>"
            "<div><span class='pill'>① 의안 검색</span><span class='pill'>② 법 조항 개정 이력</span><span class='pill'>③ 해외 법령 검색</span></div>"
            "<p style='font-size:22px;margin-top:26px'>설치 없이 압축을 풀고 더블클릭 → 내 PC의 브라우저에서 실행</p></div>", 7)

    # ---------- M1 의안 검색 ----------
    d.cap("① 의안 검색 — 내용(뜻)으로 국회 의안을 찾습니다", "제13~22대 법률안 11.8만 건의 제안이유를 미리 색인해 두었습니다", 4)
    d.type(page.locator("input[name=q]"), M1_QUERY)
    d.cap("대수와 제안일을 함께 주면 둘 다 맞는 의안만 찾습니다", "예: 제13대 ~ 제21대", 0)
    page.select_option("select[name=from_term]", "13")
    page.select_option("select[name=to_term]", "21")
    d.pause(2)
    d.cap("검색", "낱말 일치(BM25)와 의미 검색(임베딩)을 합쳐 순위를 매깁니다")
    d.waiting(lambda: (d.click(page.locator("button[type=submit]")), page.wait_for_selector("tbody tr", timeout=300_000)))
    d.cap("결과 표: 의안번호·의안명·발의자·발의일·현재 단계·의결일·요약·관련도·근거 문장·원문 링크", "", 5)
    d.hl("table thead", 3)
    first = page.locator("tbody tr").first
    d.scroll_to(first, 1)
    d.cap("근거 문장은 제안이유 원문에서 그대로 가져옵니다", "요약은 LLM이 원문만 근거로 만들고, 원문에 없는 숫자가 있으면 ⚠ 경고", 0)
    d.hl("tbody tr:first-child td.ev", 5)
    d.cap("확인할 수 없는 값은 추정하지 않고 '미확인'으로 표시합니다", "예: 13~16대는 대안 반영 연결 데이터가 없어 '미확인'", 4)
    d.wheel(600, 2)
    d.wheel(-2000, 0.5)
    d.cap("결과는 CSV · Markdown · Word · HTML로 내려받을 수 있습니다", "", 0)
    d.hl("div.meta", 4)

    # ---------- M2 개정 이력 ----------
    d.click(page.locator("header nav a", has_text="개정 이력"))
    page.wait_for_load_state("load")
    d.cap("② 법 조항 개정 이력 — 언제, 어떤 의안으로 바뀌었는지", "법제처 연혁 + 국회 의안을 공포일·공포번호로 연결", 4)
    d.type(page.locator("input[name=law]"), M2_LAW)
    d.type(page.locator("input[name=keyword]"), M2_KEYWORD)
    d.cap("검증 시나리오: '투표구선거관리위원회'는 언제 사라졌고 무엇으로 바뀌었나?", "선행법(국회의원선거법 등 4개 선거법)까지 포함해 1948년부터 추적", 3)
    d.waiting(lambda: (d.click(page.locator("button[type=submit]")), page.wait_for_load_state("load")))
    d.cap("수록 범위와 키워드 등장 횟수 변화를 먼저 보여 줍니다", "2005-08-04 제7681호에서 57회 → 0회 (소멸)", 0)
    ev = page.locator(".entry", has_text="키워드 등장 횟수가 크게 바뀐 회차")
    d.scroll_to(ev, 5)
    entry = page.locator(".entry", has_text="2005-08-04 · 법률 제7681호")
    d.scroll_to(entry, 1)
    d.cap("그 회차의 가결 의안과 '바뀐 표현'", "투표구선거관리위원회 → 읍·면·동선거관리위원회 / 투표관리관 (사용자 검토로 정답 확인)", 0)
    d.hl_loc(entry.locator(".kv"), 7)
    summ = entry.locator("details summary").first
    d.click(summ)
    d.cap("신구 조문 대비: 지운 글자는 빨간색, 더한 글자는 초록색", "띄어쓰기·한자 호환 문자만 다른 것은 변경으로 보지 않습니다", 0)
    d.wheel(480, 4)
    d.wheel(480, 2)
    # 조항 모드
    page.goto(BASE + "/history")
    d.cap("조항 하나를 현행 조문에서 거꾸로 따라갈 수도 있습니다", "공직선거법 제147조(투표소의 설치), 최신 회차부터", 0)
    d.type(page.locator("input[name=law]"), M2_LAW)
    d.type(page.locator("input[name=article]"), "제147조")
    page.check("input[name=reverse]")
    d.waiting(lambda: (d.click(page.locator("button[type=submit]")), page.wait_for_load_state("load")))
    d.pause(2)
    d.wheel(700, 3)
    d.cap("타법개정도 공포번호로 개정한 법률의 의안까지 연결합니다", "예: 2010-05-17 은행법 개정으로 '금융기관' → '은행'", 4)

    # ---------- M3 해외 법령 ----------
    d.click(page.locator("header nav a", has_text="해외 법령"))
    page.wait_for_load_state("load")
    d.cap("③ 해외 법령 검색 — 자연어 질의로 여러 나라 법령의 해당 조문을", "출처: Lexifina global-law(각국 공식 출처의 사본), 미국 헌법은 국립문서보관소", 4)
    d.type(page.locator("input[name=q]"), M3_QUERY)
    d.cap("기본 5개국(미국·영국·독일·프랑스·일본) + 유사 사례가 있으면 EU·캐나다·호주·뉴질랜드 자동 추가", "", 3)
    d.waiting(lambda: (d.click(page.locator("button", has_text="질의 나누기")), page.wait_for_load_state("load")))
    d.cap("LLM이 하위 항목과 나라별(그 나라 말) 검색어를 만듭니다 — 여기서 고칠 수 있습니다", "", 0)
    d.scroll_to(page.locator("form.entry"), 4)
    d.cap("하위 항목을 네 개로 고쳐 봅니다", "고치면 나라별 검색어를 다시 만듭니다", 0)
    ta = page.locator("textarea[name=subtopics]")
    d.move_to(ta)
    ta.click()
    ta.fill("")
    ta.type("\n".join(M3_SUBTOPICS), delay=60 if d.rec else 0)
    d.pause(1.5)
    d.waiting(lambda: (d.click(page.locator("button", has_text="검색 시작")), page.wait_for_selector("text=검색어를 다시 만들었습니다")))
    d.cap("나라별 검색어 표 — 예: 일본 中央選挙管理会, 독일 Bundeswahlleiter, 영국 Electoral Commission", "LLM이 제안한 법률은 global-law에서 실제로 확인된 것만 씁니다", 0)
    d.scroll_to(page.locator("form.entry table"), 6)
    d.cap("검색 시작", "실제 첫 검색은 5~10분 걸려 영상에서는 빨리 감습니다(같은 질의는 다음부터 수십 초)")

    def run_m3():
        d.click(page.locator("button", has_text="검색 시작"))
        page.wait_for_selector("text=요약 (국가 × 하위 항목)", timeout=1_200_000)
    d.waiting(run_m3)
    d.cap("국가 × 하위 항목 요약 표 — 조문 번호는 원문 데이터에서 읽은 값만", "", 0)
    d.scroll_to(page.locator(".entry", has_text="요약 (국가 × 하위 항목)"), 7)
    jp = page.locator(".entry", has_text="일본").filter(has=page.locator("h3", has_text="일본"))
    d.scroll_to(jp, 1)
    d.cap("나라별로 '한국어 법령명 (원어)', 번역을 먼저, 원문은 펼쳐서 대조", "공직선거법(公職選挙法) 第5条の2 — 중앙선거관리회: 위원 5명, 국회 지명·내각총리대신 임명, 임기 3년", 0)
    d.pause(5)
    det = jp.locator("details summary", has_text="원문").first
    if det.count():
        d.click(det)
        d.pause(4)
    d.cap("기관명·직위명·법령명은 한국 통용 명칭에 원어를 괄호로 병기, 번역 숫자는 원문과 자동 대조", "", 0)
    de = page.locator(".entry").filter(has=page.locator("h3", has_text="독일"))
    d.scroll_to(de, 5)
    ca = page.locator(".entry").filter(has=page.locator("h3", has_text="캐나다"))
    if ca.count():
        d.cap("캐나다는 '유사 사례' 기준을 넘어 자동으로 추가됐습니다", "s. 13 — 선거관리위원장: 하원 결의로 임명, 임기 10년, 재임 불가", 0)
        d.scroll_to(ca, 5)
    page.evaluate("() => window.scrollTo(0, 0)")
    d.cap("결과는 Word · HTML · Markdown · CSV로 내보낼 수 있습니다", "", 0)
    d.hl("div.meta", 3)

    # ---------- 설정·보안 ----------
    page.goto(BASE + "/settings")
    if d.rec:
        page.add_style_tag(content="table:first-of-type td:nth-child(2), table:first-of-type td:nth-child(3){filter:blur(7px)}")
    d.cap("설정: 인증키는 각자 발급해 이 PC의 OS 키체인에만 저장 — 어디로도 수집되지 않습니다", "(영상에서는 키 값을 가렸습니다)", 5)
    d.click(page.locator("button", has_text="연결 확인"))
    page.wait_for_load_state("load")
    if d.rec:
        page.add_style_tag(content="table:first-of-type td:nth-child(2), table:first-of-type td:nth-child(3){filter:blur(7px)}")
    d.cap("연결 확인: 국회·법제처 API를 실제로 호출해 키와 IP 등록을 점검", "새 의안 받기: 국회에서 새 의안을 받아 검색 색인에 더함", 0)
    d.scroll_to(page.locator("h2", has_text="연결 확인"), 5)
    d.scroll_to(page.locator("h2", has_text="데이터 업데이트"), 4)
    page.goto(BASE + "/help?doc=security")
    d.cap("도움말: 사용 안내 · 인증키 발급 안내 · 보안 정책", "LLM·Lexifina로 무엇이 전송되는지 명시하고, 처음 쓸 때 확인받습니다", 6)
    d.wheel(600, 2)
    d.cap("", "")
    d.title("<div><h1>LawScope</h1><p>① 의안 검색 · ② 개정 이력 · ③ 해외 법령</p>"
            "<p style='font-size:22px;margin-top:22px'>Windows · Mac 휴대용 꾸러미 / 출처: 국회 열린국회정보, 법제처 국가법령정보센터, Lexifina global-law</p>"
            "<p style='font-size:20px;color:#bcd'>값을 확인할 수 없으면 '미확인' — 추정하지 않습니다</p></div>", 6)


def cut_video(src: Path, dst: Path, fast: list[tuple[float, float]], duration: float, speed: float = 12.0):
    """빨리 감기 구간은 speed배, 나머지는 그대로 이어 붙여 MP4로."""
    import imageio_ffmpeg

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    segs, t = [], 0.0
    for a, b in sorted(fast):
        if a > t:
            segs.append((t, a, 1.0))
        segs.append((a, b, speed))
        t = b
    segs.append((t, duration, 1.0))
    parts, labels = [], []
    for i, (a, b, sp) in enumerate(segs):
        if b - a < 0.05:
            continue
        parts.append(f"[0:v]trim=start={a:.2f}:end={b:.2f},setpts=(PTS-STARTPTS)/{sp}[v{i}]")
        labels.append(f"[v{i}]")
    fc = ";".join(parts) + f";{''.join(labels)}concat=n={len(labels)}:v=1:a=0,scale={W}:{H},format=yuv420p[out]"
    subprocess.check_call([ff, "-y", "-loglevel", "error", "-i", str(src), "-filter_complex", fc, "-map", "[out]",
                           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart", str(dst)])


def main():
    # Playwright의 녹화용 ffmpeg는 프로젝트 안(dist/_build/ms-playwright)에 둔다: python -m playwright install ffmpeg
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "dist" / "_build" / "ms-playwright"))
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-warmup", action="store_true")
    args = ap.parse_args()
    start_server()
    out_dir = ROOT / "dist" / "_demo"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        if not args.skip_warmup:
            print("준비 단계: 결과를 미리 저장하는 중(처음이면 10분 안팎)…", flush=True)
            ctx = browser.new_context(viewport={"width": W, "height": H}, locale="ko-KR")
            ctx.add_init_script(OVERLAY_JS)
            page = ctx.new_page()
            page.set_default_timeout(1_200_000)
            scenario(Director(page, rec=False))
            ctx.close()
        print("녹화 단계…", flush=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, locale="ko-KR",
                                  record_video_dir=str(out_dir), record_video_size={"width": W, "height": H})
        ctx.add_init_script(OVERLAY_JS)
        page = ctx.new_page()
        page.set_default_timeout(1_200_000)
        d = Director(page, rec=True)
        try:
            scenario(d)
        except Exception:
            page.screenshot(path=str(out_dir / "error.png"))
            print("오류 화면:", out_dir / "error.png", "주소:", page.url, flush=True)
            raise
        duration = d.now()
        video = page.video.path()
        ctx.close()
        browser.close()
    dst = ROOT / "dist" / "LawScope_데모.mp4"
    cut_video(Path(video), dst, d.fast, duration)
    print(f"완료: {dst} (녹화 {duration:.0f}초, 빨리 감은 구간 {len(d.fast)}개)")


if __name__ == "__main__":
    main()
