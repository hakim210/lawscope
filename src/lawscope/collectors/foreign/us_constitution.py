"""미국 연방헌법 — global-law에 없어서 국립문서보관소(NARA) 전문 페이지에서 읽는다 (api_notes §3.5).

본문·수정헌법 1~10·11~27 세 페이지의 <h2>/<h3> 제목(Article. II. / Section. 1. / AMENDMENT XIV)과
그 아래 <p> 문단을 조문 단위로 묶는다. 번호는 제목 원문에서 읽는다.
"""

from __future__ import annotations

import html as _html
import re

from .globallaw import Provision

PAGES = [
    "https://www.archives.gov/founding-docs/constitution-transcript",
    "https://www.archives.gov/founding-docs/bill-of-rights-transcript",
    "https://www.archives.gov/founding-docs/amendments-11-27",
]
PATH_PREFIX = "us-constitution"
TITLE = "Constitution of the United States"
_TOKEN = re.compile(r"<(h[234])[^>]*>(.*?)</\1>|<p[^>]*>(.*?)</p>", re.S | re.I)
_TOP = re.compile(r"^(Article\.?\s+([IVX]+)\.?|AMENDMENT\s+([IVXL]+))$", re.I)
_SEC = re.compile(r"^Section\.?\s+(\d+)\.?$", re.I)
_STOP = ("On This Page", "Founding Documents", "Main menu")


def _clean(s: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def parse_pages(pages: list[str]) -> list[Provision]:
    out: list[Provision] = []
    for page in pages:
        top = sec = None
        buf: list[str] = []
        started = False

        def flush():
            if top and buf:
                label = top + (f", § {sec}" if sec else "")
                slug = re.sub(r"[^0-9a-z]+", "-", label.lower()).strip("-")
                out.append(Provision(f"{PATH_PREFIX}/{slug}", f"{label}\n" + "\n".join(buf)))

        for m in _TOKEN.finditer(page):
            if m.group(1):
                head = _clean(m.group(2))
                tm, sm = _TOP.match(head), _SEC.match(head)
                if tm:
                    flush()
                    buf, sec, started = [], None, True
                    top = f"Art. {tm.group(2)}" if tm.group(2) else f"Amend. {tm.group(3).upper()}"
                elif sm and started:
                    flush()
                    buf, sec = [], sm.group(1)
                elif started and any(head.startswith(s) for s in _STOP):
                    flush()
                    top, buf = None, []
                    started = False
            elif started and top:
                t = _clean(m.group(3))
                if t:
                    buf.append(t)
        flush()
    return out


def fetch(http) -> list[Provision]:
    """http: core.http.HttpClient (캐시·재시도)."""
    pages = []
    for url in PAGES:
        res = http.fetch("nara", url, {}, endpoint="constitution-transcript", max_age_s=30 * 86400)
        if res.status_code != 200:
            raise RuntimeError(f"NARA {url}: HTTP {res.status_code}")
        pages.append(res.text)
    return parse_pages(pages)
