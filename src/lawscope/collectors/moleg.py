"""법제처 국가법령정보 공동활용 Open API 수집기 (api_notes §2).

target 이름·요청 인자·응답 필드는 api_notes.md에서 공식 가이드·실제 응답으로 확인한 것만 쓴다.
출처 표기 의무: "법제처 국가법령정보센터" (api_notes §2.1).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from ..core.http import FetchResult, HttpClient
from ..core.models import Article, Field, Item, LawVersion, Paragraph, Source
from ._util import as_list, blank_to_none, parse_date

BASE = "https://www.law.go.kr/DRF/"
PROVIDER = "moleg"
ATTRIBUTION = "출처: 법제처 국가법령정보센터"
AUTH_FAIL_MARK = "사용자 정보 검증에 실패"


class MolegError(RuntimeError):
    pass


class MolegAuthError(MolegError):
    """OC 누락·미등록 또는 IP/도메인 미등록."""


def jo_code(article_no: int, branch_no: int = 0) -> str:
    """조번호 6자리: 조 4자리 + 가지 2자리 (제9조 → 000900, 제10조의2 → 001002)."""
    return f"{article_no:04d}{branch_no:02d}"


_JO_TEXT = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")


def parse_jo_text(text: str) -> str | None:
    """'제10조의2' → '001002'."""
    m = _JO_TEXT.search(text or "")
    if not m:
        return None
    return jo_code(int(m.group(1)), int(m.group(2) or 0))


_AMEND_NOTE = re.compile(r"\s*<(?:개정|신설|전문개정|본조신설|삭제|종전)[^>]*>")


def normalize_article_text(text: str) -> str:
    """비교용 정규화: '<개정 2006.2.21, …>' 같은 연혁 주석과 중복 공백 제거."""
    t = _AMEND_NOTE.sub("", text or "")
    return re.sub(r"\s+", " ", t).strip()


class MolegClient:
    def __init__(self, http: HttpClient, oc: str | None):
        self.http = http
        self.oc = oc

    def _get(self, endpoint: str, params: dict[str, Any], *, cache: bool = True, max_age_s: float | None = None) -> tuple[Any, Source]:
        if not self.oc:
            raise MolegAuthError("법제처 인증값(MOLEG_OC)이 없어 법령 연혁을 조회할 수 없습니다.")
        q = {"OC": self.oc, "type": "JSON", **params}

        def ok(res: FetchResult) -> bool:
            if AUTH_FAIL_MARK in res.text:
                return False
            try:
                res.json()
                return True
            except Exception:
                return False

        # 법제처는 연속 조회 중 간헐적 404가 보고됨(api_notes §2.1) → 404도 재시도
        res = self.http.fetch(PROVIDER, BASE + endpoint, q, endpoint=f"{endpoint}?target={params.get('target')}",
                              cache=cache, max_age_s=max_age_s, cache_if=ok,
                              retry_statuses=(404, 429, 500, 502, 503, 504))
        if AUTH_FAIL_MARK in res.text:
            raise MolegAuthError(
                "법제처 사용자 검증에 실패했습니다. 인증값(OC)과, open.law.go.kr에 이 PC의 IP 주소 등록 여부를 확인하세요."
            )
        if res.status_code != 200:
            raise MolegError(f"HTTP {res.status_code}: {res.text[:200]}")
        try:
            return res.json(), res.source
        except ValueError as e:
            raise MolegError(f"JSON이 아닌 응답: {res.text[:200]}") from e

    # ---- 법령 검색 ----
    def find_law(self, name: str, *, exact: bool = True) -> list[dict]:
        data, _ = self._get("lawSearch.do", {"target": "law", "query": name, "display": 100})
        rows = as_list(data.get("LawSearch", {}).get("law"))
        out = [{
            "law_id": r.get("법령ID"), "mst": r.get("법령일련번호"), "name": r.get("법령명한글"),
            "kind": r.get("법령구분명"), "prom_date": parse_date(r.get("공포일자")),
            "prom_no": r.get("공포번호"), "eff_date": parse_date(r.get("시행일자")),
        } for r in rows]
        if exact:
            exact_rows = [r for r in out if r["name"] == name]
            return exact_rows or out
        return out

    # ---- 연혁 ----
    def list_versions(self, law_id: str, *, max_age_s: float | None = None) -> list[LawVersion]:
        """target=eflaw + LID + nw=1,2,3 전체 페이지. 시행일 단위 행을 법령일련번호(MST)로 묶는다."""
        page = 1
        rows: list[tuple[dict, Source]] = []
        while True:
            data, src = self._get("lawSearch.do", {"target": "eflaw", "LID": law_id, "nw": "1,2,3",
                                                   "display": 100, "page": page, "sort": "efasc"},
                                 max_age_s=max_age_s)
            body = data.get("LawSearch", {})
            batch = as_list(body.get("law"))
            rows.extend((r, src) for r in batch)
            total = int(body.get("totalCnt") or 0)
            if not batch or len(rows) >= total:
                break
            page += 1
        by_mst: dict[str, LawVersion] = {}
        for r, src in rows:
            mst = r.get("법령일련번호")
            if not mst:
                continue
            eff = parse_date(r.get("시행일자"))
            if mst in by_mst:
                v = by_mst[mst]
                if eff and (v.eff_date is None or eff < v.eff_date):
                    v.eff_date = eff
                continue
            kind = blank_to_none(r.get("제개정구분명"))
            by_mst[mst] = LawVersion(
                law_id=r.get("법령ID") or law_id, mst=mst, law_name=r.get("법령명한글") or "",
                prom_date=parse_date(r.get("공포일자")), prom_no=blank_to_none(r.get("공포번호")),
                eff_date=eff, rev_kind=kind, is_other_law_amendment=(kind == "타법개정"), sources=[src],
            )
        return sorted(by_mst.values(), key=lambda v: (v.prom_date or date.min, v.prom_no or "", v.mst))

    def get_version(self, mst: str, eff_date: date | None = None, *, jo: str | None = None) -> tuple[dict, Source]:
        """과거 버전 본문. eff_date가 있으면 target=eflaw, 없으면 target=law. jo 지정 시 해당 조문만."""
        params: dict[str, Any] = {"MST": mst}
        if eff_date:
            params.update({"target": "eflaw", "efYd": eff_date.strftime("%Y%m%d")})
        else:
            params["target"] = "law"
        if jo:
            params["JO"] = jo
        data, src = self._get("lawService.do", params)
        law = data.get("법령")
        if law is None:
            raise MolegError(f"본문 응답에 '법령' 키가 없습니다: {str(data)[:200]}")
        return law, src

    def search_law_ids(self, name: str) -> list[dict]:
        """폐지된 법률까지 이름으로 찾는다(target=eflaw, nw=1 연혁 포함). 이름이 정확히 같은 것만, 법령ID별 1건."""
        data, _ = self._get("lawSearch.do", {"target": "eflaw", "query": name, "nw": "1,2,3", "display": 100})
        out: dict[str, dict] = {}
        for r in as_list(data.get("LawSearch", {}).get("law")):
            if r.get("법령명한글") == name and r.get("법령ID"):
                out.setdefault(r["법령ID"], {"law_id": r["법령ID"], "name": name, "kind": r.get("법령구분명")})
        return list(out.values())

    def article_history(self, law_id: str, jo: str) -> tuple[list[dict], Source]:
        """lawService.do?target=lsJoHstInf: 조문별 변경 이력(후보 회차 선별용 — 확정은 본문 diff로)."""
        data, src = self._get("lawService.do", {"target": "lsJoHstInf", "ID": law_id, "JO": jo, "display": 100})
        rows = as_list(data.get("LawService", {}).get("law"))
        out = []
        for r in rows:
            jo_info = r.get("조문정보", {}) or {}
            law_info = r.get("법령정보", {}) or {}
            out.append({
                "jo": jo_info.get("조문번호"), "reason": jo_info.get("변경사유"),
                "changed_on": parse_date(jo_info.get("조문변경일")),
                "mst": law_info.get("법령일련번호"), "prom_date": parse_date(law_info.get("공포일자")),
                "prom_no": law_info.get("공포번호"), "eff_date": parse_date(law_info.get("시행일자")),
                "rev_kind": law_info.get("제개정구분명"),
            })
        return out, src

    def old_and_new(self, mst: str) -> tuple[dict, Source]:
        """oldAndNew: 직전 버전 대비 신구 조문 대비표(보조 자료)."""
        data, src = self._get("lawService.do", {"target": "oldAndNew", "MST": mst})
        return data.get("OldAndNewService", data), src


def _txt(x: Any) -> str:
    """법제처 본문의 내용 필드는 문자열 또는 (중첩) 배열로 온다 → 줄바꿈으로 이은 문자열."""
    if x is None:
        return ""
    if isinstance(x, list):
        return "\n".join(t for t in (_txt(i) for i in x) if t)
    return str(x)


def parse_articles(law: dict, law_id: str | None = None, mst: str | None = None) -> list[Article]:
    """본문 JSON('법령') → Article 목록. 필드가 버전마다 다를 수 있어 모두 선택적으로 읽는다."""
    info = law.get("기본정보", {}) or {}
    law_id = law_id or info.get("법령ID") or ""
    key = law.get("법령키", "")
    units = as_list((law.get("조문") or {}).get("조문단위"))
    out: list[Article] = []
    for u in units:
        no = blank_to_none(u.get("조문번호"))
        branch = blank_to_none(u.get("조문가지번호"))
        code = jo_code(int(no), int(branch or 0)) if no and str(no).isdigit() else None
        paras = []
        for p in as_list(u.get("항")):
            items = []
            for h in (as_list(p.get("호")) if isinstance(p, dict) else []):
                if not isinstance(h, dict):
                    items.append(Item(text=_txt(h)))
                    continue
                subs = [Item(no=m.get("목번호"), text=_txt(m.get("목내용"))) if isinstance(m, dict) else Item(text=_txt(m))
                        for m in as_list(h.get("목"))]
                items.append(Item(no=h.get("호번호"), text=_txt(h.get("호내용")), subitems=subs))
            if not isinstance(p, dict):
                paras.append(Paragraph(text=_txt(p)))
                continue
            paras.append(Paragraph(no=p.get("항번호"), text=_txt(p.get("항내용")), items=items))
        moved_from = blank_to_none(u.get("조문이동이전"))
        moved_to = blank_to_none(u.get("조문이동이후"))
        out.append(Article(
            law_id=law_id, mst=mst or key, jo_code=code, article_no=no, branch_no=branch,
            kind=u.get("조문여부"), title=blank_to_none(u.get("조문제목")), text=_txt(u.get("조문내용")),
            paragraphs=paras,
            moved_from=Field.ok(moved_from) if moved_from and moved_from != "000000" else Field.missing(),
            moved_to=Field.ok(moved_to) if moved_to and moved_to != "000000" else Field.missing(),
        ))
    return out


_BUCHIK_AMENDER = re.compile(r"부칙\s*\(([^)]+)\)\s*<\s*제?\s*(\d+)\s*호\s*,\s*([\d.]+)\s*>")


def amending_law_from_version(law: dict) -> Field[str]:
    """타법개정 버전에서 개정한 법률명을 원문(부칙 머리말)으로 찾는다. 못 찾으면 '미확인'.

    근거(api_notes §2.6): 부칙 첫 줄 "부칙(형사소송법) <제21857호,2026.8.4>"의 공포번호가
    기본정보.공포번호와 같은 항목.
    """
    info = law.get("기본정보", {}) or {}
    prom_no = str(info.get("공포번호") or "").lstrip("0")
    for unit in as_list((law.get("부칙") or {}).get("부칙단위")):
        content = unit.get("부칙내용")
        lines: list[str] = []
        for x in as_list(content):
            lines.extend(as_list(x) if isinstance(x, list) else [x])
        head = " ".join(str(s) for s in lines[:2])
        m = _BUCHIK_AMENDER.search(head)
        if m and m.group(2).lstrip("0") == prom_no:
            return Field.ok(m.group(1).strip())
    return Field.missing(note="부칙 머리말에서 개정 법률명을 찾지 못함")


_ABOLISH = re.compile(r"(?:폐지법률|다른\s*법률의\s*폐지)[^)]*\)\s*(.+?)(?:은|는)\s*(?:이를\s*)?폐지한다")


def abolished_law_names(law: dict) -> list[str]:
    """제정·전부개정 버전의 부칙에서 '…법ㆍ…법 및 …법은 이를 폐지한다'에 나온 법률명을 원문 그대로 뽑는다."""
    info = law.get("기본정보", {}) or {}
    prom_no = str(info.get("공포번호") or "").lstrip("0")
    names: list[str] = []
    for unit in as_list((law.get("부칙") or {}).get("부칙단위")):
        text = _txt(unit.get("부칙내용"))
        head = text.split("\n", 1)[0]
        m_no = re.search(r"제\s*(\d+)\s*호", head)
        if prom_no and m_no and m_no.group(1).lstrip("0") != prom_no:
            continue  # 이 버전의 부칙만 본다
        for line in text.split("\n"):
            m = _ABOLISH.search(line)
            if not m:
                continue
            for part in re.split(r"\s*(?:ㆍ|·|,|및)\s*", m.group(1)):
                part = part.strip()
                if part.endswith(("법", "법률")) and part not in names:
                    names.append(part)
    return names
