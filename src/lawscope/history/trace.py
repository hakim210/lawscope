"""M2 개정 이력 추적 (PROMPT §5, PLAN §10).

모드
- 연혁 전체: 조항·키워드 없이 법령명만 → 모든 회차와 가결 의안
- 조항: 기준 시점(around, 기본 현행)의 조 번호에서 출발해 앞뒤 회차로 같은 조문을 따라간다(이동 포함)
- 키워드: 회차마다 키워드가 들어 있는 조문을 비교해 등장·소멸·개정·이동과 분리·통합 후보를 찾는다
- 역추적(reverse): 같은 결과를 최신 회차부터 보여 준다

원칙: 이동·분리·통합은 텍스트 유사도로 만든 "후보"이며 근거 점수와 함께 표시하고 확정하지 않는다.
의안 연결 실패는 "미확인"으로 남기고 추정해서 채우지 않는다.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from ..collectors.moleg import ATTRIBUTION, MolegError, parse_jo_text
from ..core.models import DiffSegment, Field, Status
from ..core.timing import timed
from .diff import char_diff, containment, render_text, similarity, squash
from .match import BillMatch, BillRef, absorbed_bills, match_bills
from .sync import Lineage, VersionRow, fetch_all_articles, find_predecessors, stored_versions, sync_versions

MOVE_MIN_SIM = 0.6  # 다른 번호의 조문을 같은 조문으로 볼 최소 유사도
SAME_JO_MIN_SIM = 0.35  # 같은 번호라도 이보다 낮으면 다른 조문으로 의심
SPLIT_MIN_CONTAIN = 0.5
MAX_REPL_CHARS = 40
SKIP_FETCH_KINDS = ("폐지", "타법폐지", "일괄폐지")
_DELETED = re.compile(r"^제\s*\d+\s*조(?:의\s*\d+)?\s*(?:\([^)]*\))?\s*삭제")


class HistoryError(RuntimeError):
    pass


def jo_label(jo: str | None) -> str:
    if not jo or len(jo) != 6 or not jo.isdigit():
        return jo or "?"
    n, b = int(jo[:4]), int(jo[4:])
    return f"제{n}조" + (f"의{b}" if b else "")


@dataclass
class Art:
    jo: str
    title: str | None
    text: str  # 정규화한 전체 조문
    moved_from: str | None = None

    @property
    def deleted(self) -> bool:
        return bool(_DELETED.match(self.text))

    def label(self) -> str:
        return jo_label(self.jo) + (f"({self.title})" if self.title else "")


@dataclass
class ArticleDiff:
    old_jo: str | None
    new_jo: str | None
    change_type: str  # 신설/삭제/개정/이동/키워드 등장/키워드 소멸
    old_text: str | None
    new_text: str | None
    segments: list[DiffSegment]
    old_title: str | None = None
    new_title: str | None = None
    move_score: float | None = None

    def label(self) -> str:
        if self.old_jo and self.new_jo and self.old_jo != self.new_jo:
            return f"{jo_label(self.old_jo)} → {jo_label(self.new_jo)}"
        return jo_label(self.new_jo or self.old_jo) + (f"({self.new_title or self.old_title})"
                                                        if (self.new_title or self.old_title) else "")

    def diff_text(self, context: int | None = 40) -> str:
        return render_text(self.segments, context)


@dataclass
class Move:
    kind: str  # 이동 / 분리 / 통합 (모두 후보)
    sources: list[str]
    targets: list[str]
    scores: list[float]
    basis: str

    def display(self) -> str:
        s = ", ".join(jo_label(x) for x in self.sources)
        t = ", ".join(jo_label(x) for x in self.targets)
        sc = ", ".join(f"{x:.2f}" for x in self.scores)
        return f"{self.kind} 후보: {s} → {t} (근거 점수 {sc}; {self.basis})"


@dataclass
class TimelineEntry:
    version: VersionRow
    match: BillMatch
    absorbed: list[BillRef] = field(default_factory=list)
    absorbed_note: str = ""
    other_law: Field[str] = field(default_factory=lambda: Field.missing(Status.NA))
    changes: list[ArticleDiff] = field(default_factory=list)
    moves: list[Move] = field(default_factory=list)
    replacements: list[tuple[str, str, int]] = field(default_factory=list)  # (원래 표현, 바뀐 표현, 횟수)
    explanation: Field[str] = field(default_factory=lambda: Field.missing(Status.NA, "설명 생략"))
    evidence: list[str] = field(default_factory=list)
    baseline: bool = False  # 비교 대상 이전 회차가 없음(법령의 첫 수록 회차)

    def as_display(self) -> dict:
        v = self.version
        return {
            "prom_date": v.prom_date.isoformat() if v.prom_date else "미확인",
            "prom_no": f"제{v.prom_no_int}호" if v.prom_no_int else "미확인",
            "eff_date": v.eff_date.isoformat() if v.eff_date else "미확인",
            "rev_kind": v.rev_kind or "미확인",
            "law_name": v.law_name,
            "bills": self.match.display(),
            "match_basis": self.match.basis,
            "changed": "\n".join(f"{c.label()} [{c.change_type}]" for c in self.changes) or ("(첫 수록 회차)" if self.baseline else ""),
            "diff": "\n\n".join(f"{c.label()}: {c.diff_text()}" for c in self.changes),
            "moves": "\n".join(m.display() for m in self.moves),
            "replacements": "\n".join(f"'{a}' → '{b}' ({n}곳)" for a, b, n in self.replacements),
            "explanation": (self.explanation.display() if self.explanation.value is None
                            else self.explanation.value + (f" {self.explanation.note}" if self.explanation.note else "")),
            "evidence": "\n".join(f"“{e}”" for e in self.evidence),
            "absorbed": "\n".join(b.label() for b in self.absorbed) or (self.absorbed_note or "없음"),
            "other_law": self.other_law.display() if self.other_law.status != Status.NA else "해당 없음",
        }


COLUMNS = [
    ("prom_date", "공포일"), ("prom_no", "공포번호"), ("eff_date", "시행일"), ("rev_kind", "제개정 구분"),
    ("law_name", "법령명"), ("bills", "가결 의안"), ("match_basis", "의안 연결 근거"), ("changed", "변경 조문"),
    ("diff", "신구 조문 대비"), ("replacements", "바뀐 표현"), ("moves", "이동·분리·통합(후보)"),
    ("explanation", "변경 내용 설명"), ("evidence", "설명 근거(원문)"), ("absorbed", "대안반영폐기 의안"),
    ("other_law", "타법개정 연결"),
]


@dataclass
class HistoryResult:
    law_name: str
    law_id: str
    mode: str
    query_desc: str
    coverage: list[str] = field(default_factory=list)
    lineage: list[Lineage] = field(default_factory=list)
    timeline: list[TimelineEntry] = field(default_factory=list)
    keyword_counts: list[tuple[VersionRow, dict[str, int]]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0

    def rows(self) -> list[dict]:
        return [e.as_display() for e in self.timeline]

    def keyword_events(self) -> list[str]:
        """회차별 키워드 등장 횟수(조문 전체)가 바뀐 지점. 같은 법령 안에서만 비교한다."""
        out = []
        prev: dict[str, tuple[str, dict[str, int]]] = {}
        for v, counts in sorted(self.keyword_counts, key=lambda x: (x[0].prom_date or date.min, x[0].prom_no_int or 0)):
            p = prev.get(v.law_id)
            if p is None:
                if any(counts.values()):
                    out.append(f"{v.prom_date} 제{v.prom_no_int}호 {v.law_name}: " +
                               ", ".join(f"'{k}' {n}회" for k, n in counts.items()) + " (수록 첫 회차)")
            else:
                diffs = [(k, p[1].get(k, 0), n) for k, n in counts.items() if p[1].get(k, 0) != n]
                big = [(k, a, b) for k, a, b in diffs if b == 0 or a == 0 or abs(b - a) >= 3]
                if big:
                    out.append(f"{v.prom_date} 제{v.prom_no_int}호 {v.law_name}: " + ", ".join(
                        f"'{k}' {a}→{b}회" + (" (소멸)" if b == 0 else " (등장)" if a == 0 else "") for k, a, b in big))
            prev[v.law_id] = (v.mst, counts)
        return out

    def header(self) -> list[str]:
        return self.coverage + self.warnings

    def footer(self) -> list[str]:
        out = [f"질의: {self.query_desc} / 회차 {len(self.timeline)}건 / 소요 {self.elapsed_s:.1f}초"]
        out += [f"선행법: {ln.law_name}({ln.law_id}) — {ln.basis} "
                f"({'사용자 확인됨' if ln.confirmed else '규칙으로 연결, 사용자 확인 전'})" for ln in self.lineage]
        out.append(f"{ATTRIBUTION} (연혁·조문), 국회 열린국회정보 OpenAPI (의안). 신구 대비는 정규화한 조문 기준이며 "
                   "[-삭제-] {+추가+}로 표시합니다. 이동·분리·통합은 텍스트 유사도로 만든 후보입니다.")
        return out


# ---------------------------------------------------------------------------
def _load_arts(conn, mst: str) -> dict[str, Art]:
    out = {}
    for r in conn.execute("SELECT jo_code, title, text_norm, raw_json FROM law_articles WHERE mst=? ORDER BY seq", (mst,)):
        mf = None
        try:
            mf = json.loads(r["raw_json"] or "{}").get("moved_from")
        except ValueError:
            pass
        out[r["jo_code"]] = Art(r["jo_code"], r["title"], r["text_norm"] or "", mf if mf and mf != "000000" else None)
    return out


def _same(a: str | None, b: str | None) -> bool:
    """띄어쓰기만 다르거나 한자 호환 문자(예: 里/里)만 다른 경우는 같은 조문으로 본다."""
    return _canon(a) == _canon(b)


def _canon(t: str | None) -> str:
    return unicodedata.normalize("NFKC", squash(t or ""))


def _has(text: str, kw: str) -> bool:
    return _canon(kw) in _canon(text)


def _stored_law(conn, law_name: str) -> tuple[str, str, list[VersionRow]] | None:
    """DB에 저장된 연혁에서 법령명(현재 또는 옛 이름)이 같은 법령을 찾는다."""
    row = conn.execute("SELECT law_id FROM law_versions WHERE law_name=? ORDER BY prom_date DESC LIMIT 1",
                       (law_name,)).fetchone()
    if not row:
        return None
    vs = stored_versions(conn, row[0])
    return row[0], vs[-1].law_name if vs else law_name, vs


def _resolve_law(app, law_name: str) -> tuple[str, str]:
    rows = app.moleg.find_law(law_name)
    exact = [r for r in rows if r["name"] == law_name and r.get("law_id")]
    if exact:
        return exact[0]["law_id"], law_name
    ids = app.moleg.search_law_ids(law_name)  # 폐지된 법률
    if ids:
        return ids[0]["law_id"], law_name
    names = ", ".join(sorted({r["name"] for r in rows})[:10])
    raise HistoryError(f"'{law_name}'과 이름이 같은 법령을 찾지 못했습니다." + (f" 비슷한 이름: {names}" if names else ""))


def _lineage_chain(app, law_id: str, versions: list[VersionRow], depth: int = 2) -> list[Lineage]:
    out: list[Lineage] = []
    frontier = [(law_id, versions)]
    seen = {law_id}
    for _ in range(depth):
        nxt = []
        for lid, vs in frontier:
            for ln in find_predecessors(app, lid, vs):
                if ln.law_id in seen:
                    continue
                seen.add(ln.law_id)
                out.append(ln)
                nxt.append((ln.law_id, stored_versions(app.db, ln.law_id)))
        frontier = nxt
    return out


def _coverage(conn, law_vs: dict[str, list[VersionRow]]) -> list[str]:
    out = []
    for lid, vs in law_vs.items():
        if not vs:
            continue
        first, last = vs[0], vs[-1]
        note = f"{first.law_name}({lid}): {first.prom_date} 공포분부터 법제처 연혁 수록"
        if first.rev_kind not in ("제정", "폐지제정"):
            note += f" — 첫 회차의 제개정 구분이 '{first.rev_kind}'이므로 그 이전 연혁은 미수록(미확인)"
        if last.rev_kind in SKIP_FETCH_KINDS:
            note += f", {last.prom_date} {last.rev_kind}"
        out.append(note)
    first_bill = conn.execute("SELECT MIN(age), MIN(propose_date) FROM bills").fetchone()
    if first_bill and first_bill[0]:
        out.append(f"의안 연결은 국회 의안 데이터 제{first_bill[0]}대({first_bill[1]} 제안분)부터 가능. 그 이전 회차는 '미확인'")
    return out


def _word_replacements(old: str, new: str, keywords: list[str]) -> Counter:
    """어절 단위 diff에서 키워드가 들어 있던 표현이 무엇으로 바뀌었는지 센다."""
    tok = re.compile(r"[^\s,.;:()「」『』\"'“”]+")
    a, b = tok.findall(old), tok.findall(new)
    c: Counter = Counter()
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag not in ("replace", "delete"):
            continue
        src = " ".join(a[i1:i2])
        dst = " ".join(b[j1:j2]) or "(삭제)"
        # 긴 구간은 문장 재배열이라 '표현 치환'으로 보기 어렵다 → 짧은 치환만 센다
        if any(_has(src, k) for k in keywords) and len(src) <= MAX_REPL_CHARS and len(dst) <= MAX_REPL_CHARS:
            c[(src, dst)] += 1
    return c


def _diff(old: Art | None, new: Art | None, ctype: str, score: float | None = None) -> ArticleDiff:
    return ArticleDiff(old.jo if old else None, new.jo if new else None, ctype, old.text if old else None,
                       new.text if new else None, char_diff(old.text if old else "", new.text if new else ""),
                       old.title if old else None, new.title if new else None, score)


def _best_match(target: Art, pool: dict[str, Art], exclude: set[str] = frozenset()) -> tuple[str | None, float]:
    best, score = None, 0.0
    for jo, a in pool.items():
        if jo in exclude or a.deleted:
            continue
        s = similarity(target.text, a.text)
        if s > score:
            best, score = jo, s
    return best, score


def _compare_keyword(prev: dict[str, Art], cur: dict[str, Art], keywords: list[str]):
    """키워드 조문 기준으로 두 회차를 비교 → (변경 목록, 이동·분리·통합 후보, 표현 치환)."""
    kp = {jo for jo, a in prev.items() if not a.deleted and any(_has(a.text, k) for k in keywords)}
    kc = {jo for jo, a in cur.items() if not a.deleted and any(_has(a.text, k) for k in keywords)}
    changes: list[ArticleDiff] = []
    moves: list[Move] = []
    repl: Counter = Counter()
    paired_new: set[str] = set()
    for jo in sorted(kp):
        old = prev[jo]
        new = cur.get(jo)
        same_sim = similarity(old.text, new.text) if new and not new.deleted else 0.0
        target = new
        if new is None or new.deleted or same_sim < SAME_JO_MIN_SIM:
            bj, bs = _best_match(old, cur)
            if bj and bj != jo and bs >= MOVE_MIN_SIM:
                target = cur[bj]
                moves.append(Move("이동", [jo], [bj], [round(bs, 2)], "문자 3-gram 유사도"))
        if target is None or target.deleted:
            changes.append(_diff(old, target, "삭제"))
        elif not _same(target.text, old.text):
            had = any(_has(target.text, k) for k in keywords)
            changes.append(_diff(old, target, "개정" if had else "키워드 소멸",
                                 None if target.jo == jo else round(similarity(old.text, target.text), 2)))
            repl += _word_replacements(old.text, target.text, keywords)
        if target is not None:
            paired_new.add(target.jo)
    for jo in sorted(kc - paired_new):
        new = cur[jo]
        old = prev.get(jo)
        if old is None:
            changes.append(_diff(None, new, "신설"))
        elif not _same(old.text, new.text):
            changes.append(_diff(old, new, "키워드 등장" if not any(_has(old.text, k) for k in keywords) else "개정"))
    # 분리 후보: 키워드가 사라지거나 삭제된 옛 조문 1개의 내용이 이번에 바뀐 새 조문 여러 개에 나뉘어 들어감
    changed_new = [jo for jo, a in cur.items() if not a.deleted and (jo not in prev or not _same(prev[jo].text, a.text))]
    for ch in changes:
        if ch.change_type not in ("키워드 소멸", "삭제") or not ch.old_text:
            continue
        hits = []
        for jo in changed_new:
            sc = containment(cur[jo].text, ch.old_text)
            if sc >= SPLIT_MIN_CONTAIN:
                hits.append((jo, round(sc, 2)))
        if len(hits) >= 2:
            hits.sort(key=lambda x: -x[1])
            moves.append(Move("분리", [ch.old_jo], [h[0] for h in hits[:6]], [h[1] for h in hits[:6]],
                              "새 조문 글자 3-gram이 옛 조문에 포함된 비율"))
    # 통합 후보: 바뀐 새 조문 1개가 바뀐 옛 키워드 조문 여러 개를 포함
    old_changed = [c.old_jo for c in changes if c.old_jo and c.change_type != "신설"]
    for jo in changed_new:
        hits = [(o, round(containment(prev[o].text, cur[jo].text), 2)) for o in old_changed]
        hits = [h for h in hits if h[1] >= SPLIT_MIN_CONTAIN]
        if len(hits) >= 2:
            moves.append(Move("통합", [h[0] for h in hits], [jo], [h[1] for h in hits],
                              "옛 조문 글자 3-gram이 새 조문에 포함된 비율"))
    return changes, moves, repl


def _follow(prev: dict[str, Art], cur_art: Art) -> tuple[Art | None, float, str]:
    """cur 회차의 조문이 prev 회차의 어느 조문이었는지 찾는다 → (조문, 유사도, 근거)."""
    if cur_art.moved_from and cur_art.moved_from in prev:
        return prev[cur_art.moved_from], similarity(prev[cur_art.moved_from].text, cur_art.text), "법제처 조문이동이전 필드"
    same = prev.get(cur_art.jo)
    s_same = similarity(same.text, cur_art.text) if same and not same.deleted else 0.0
    if s_same >= SAME_JO_MIN_SIM:
        return same, s_same, "같은 조 번호"
    bj, bs = _best_match(cur_art, prev)
    if bj and bs >= MOVE_MIN_SIM:
        return prev[bj], bs, "문자 3-gram 유사도(이동 후보)"
    if same and not same.deleted:
        return same, s_same, "같은 조 번호(내용 유사도 낮음)"
    return None, 0.0, ""


def _follow_forward(cur: dict[str, Art], prev_art: Art) -> tuple[Art | None, float, str]:
    for a in cur.values():
        if a.moved_from == prev_art.jo:
            return a, similarity(prev_art.text, a.text), "법제처 조문이동이전 필드"
    same = cur.get(prev_art.jo)
    s_same = similarity(same.text, prev_art.text) if same and not same.deleted else 0.0
    if s_same >= SAME_JO_MIN_SIM:
        return same, s_same, "같은 조 번호"
    bj, bs = _best_match(prev_art, cur)
    if bj and bs >= MOVE_MIN_SIM:
        return cur[bj], bs, "문자 3-gram 유사도(이동 후보)"
    if same:
        return same, s_same, "같은 조 번호(내용 유사도 낮음)"
    return None, 0.0, ""


def _make_entry(conn, v: VersionRow) -> TimelineEntry:
    names = [v.law_name] + ([v.amending_law] if v.amending_law else [])
    m = match_bills(conn, v.prom_date, v.prom_no_int, names)
    e = TimelineEntry(version=v, match=m)
    if m.status == Status.OK:
        for b in m.bills:
            e.absorbed.extend(absorbed_bills(conn, b.bill_id))
        if not e.absorbed:
            ages = [b.age for b in m.bills if b.age]
            if ages and max(ages) <= 16:
                e.absorbed_note = "미확인(13~16대는 대안반영 연결 데이터가 제공되지 않음)"
            elif any("(대안)" in b.name for b in m.bills):
                e.absorbed_note = "미확인(대안이지만 연결된 원안 기록 없음)"
            else:
                e.absorbed_note = "없음(대안이 아니며, 이 의안에 반영되어 폐기된 원안 기록 없음)"
    else:
        e.absorbed_note = "미확인(가결 의안 미연결)"
    if v.rev_kind == "타법개정":
        if v.amending_law:
            label = v.amending_law + (f" — 의안 {m.bills[0].bill_no}" if m.status == Status.OK and m.bills else " — 의안 미확인")
            e.other_law = Field.ok(label)
        elif m.status == Status.OK and m.bills:
            e.other_law = Field.ok(f"{m.bills[0].name} — 의안 {m.bills[0].bill_no} (공포번호로 연결)")
        else:
            e.other_law = Field.missing(note="개정한 법률명을 부칙에서 찾지 못함" if v.fetched else "본문 미수집")
    return e


# ---------------------------------------------------------------------------
def trace(app, law_name: str, *, article: str | None = None, keyword: str | None = None, around: int | None = None,
          reverse: bool = False, with_predecessors: bool = True, explain: bool = False, workers: int = 4,
          progress=None) -> HistoryResult:
    conn = app.db
    kws = [k.strip() for k in re.split(r"[,，]", keyword or "") if k.strip()]
    mode = "조항" if article else ("키워드" if kws else "연혁 전체")
    desc = law_name + (f" {article}" if article else "") + (f" 키워드 {', '.join(kws)}" if kws else "") + \
        (f" {around}년 무렵" if around else "") + (" (역추적)" if reverse else "")
    t0 = time.perf_counter()
    with timed(conn, "M2", "history.trace", {"query": desc}):
        offline_note = None
        try:
            law_id, name = _resolve_law(app, law_name)
            versions = sync_versions(app, law_id)
        except MolegError as e:
            # 법제처 연결 실패(인증값 없음, IP 미등록, 장애) → 꾸러미·이전 조회로 저장된 자료가 있으면 그것으로 보여 준다
            stored = _stored_law(conn, law_name)
            if not stored:
                raise HistoryError(f"{e} (이 법령은 저장된 자료도 없습니다)") from e
            law_id, name, versions = stored
            last = conn.execute("SELECT MAX(articles_fetched_at) FROM law_versions WHERE law_id=?", (law_id,)).fetchone()[0]
            offline_note = (f"법제처에 연결하지 못해 저장된 자료로 표시합니다(마지막 수집 {last or '미확인'}). "
                            f"그 뒤의 개정은 빠져 있을 수 있습니다. 원인: {e}")
        if not versions:
            raise HistoryError(f"{name}의 연혁을 법제처에서 받지 못했습니다.")
        res = HistoryResult(law_name=name, law_id=law_id, mode=mode, query_desc=desc)
        if offline_note:
            res.warnings.append(offline_note)
        law_vs: dict[str, list[VersionRow]] = {}
        if with_predecessors and mode != "조항":
            try:
                res.lineage = _lineage_chain(app, law_id, versions)
            except MolegError as e:
                res.warnings.append(f"선행법을 찾지 못했습니다(법제처 연결 실패: {e})")
            for ln in reversed(res.lineage):
                law_vs[ln.law_id] = stored_versions(conn, ln.law_id)
        law_vs[law_id] = versions
        res.coverage = _coverage(conn, law_vs)

        if mode == "연혁 전체":
            for vs in law_vs.values():
                if not with_predecessors and vs is not versions:
                    continue
                for v in vs:
                    res.timeline.append(_make_entry(conn, v))
        else:
            fetchable = {lid: [v for v in vs if v.rev_kind not in SKIP_FETCH_KINDS] for lid, vs in law_vs.items()}
            for lid, vs in fetchable.items():
                try:
                    fetch_all_articles(app, vs, workers=workers, progress=progress,
                                       label=f"조문 수집: {vs[0].law_name if vs else lid}")
                except MolegError as e:
                    got = [v for v in vs if v.fetched]
                    res.warnings.append(f"{vs[0].law_name if vs else lid}: 조문을 받지 못한 회차 {len(vs) - len(got)}개는 "
                                        f"비교에서 빠졌습니다(법제처 연결 실패: {e})")
                    fetchable[lid] = got
            if mode == "키워드":
                _run_keyword(app, res, fetchable, kws, around)
            else:
                _run_article(app, res, fetchable[law_id], article, around)
        res.timeline.sort(key=lambda e: (e.version.prom_date or date.min, e.version.prom_no_int or 0), reverse=reverse)
        if explain:
            from .explain import explain_entry
            for e in res.timeline:
                if e.changes:
                    explain_entry(app, res, e)
    res.elapsed_s = time.perf_counter() - t0
    return res


def _run_keyword(app, res: HistoryResult, law_vs: dict[str, list[VersionRow]], kws: list[str], around: int | None):
    conn = app.db
    entries: list[TimelineEntry] = []
    for lid, vs in law_vs.items():
        prev: dict[str, Art] | None = None
        for v in vs:
            cur = _load_arts(conn, v.mst)
            counts = {k: sum(_canon(a.text).count(_canon(k)) for a in cur.values()) for k in kws}
            res.keyword_counts.append((v, counts))
            if prev is None:
                if any(counts.values()):
                    e = _make_entry(conn, v)
                    e.baseline = True
                    e.changes = [_diff(None, a, "키워드 등장") for a in cur.values()
                                 if not a.deleted and any(_has(a.text, k) for k in kws)]
                    entries.append(e)
            else:
                changes, moves, repl = _compare_keyword(prev, cur, kws)
                if changes:
                    e = _make_entry(conn, v)
                    e.changes, e.moves = changes, moves
                    e.replacements = [(a, b, n) for (a, b), n in repl.most_common(8)]
                    entries.append(e)
            prev = cur
    if not any(sum(c.values()) for _, c in res.keyword_counts):
        res.warnings.append(f"키워드 {', '.join(kws)}가 수록된 어느 회차의 조문에도 없습니다.")
    if around:
        near = [e for e in entries if e.version.prom_date and abs(e.version.prom_date.year - around) <= 5]
        if near:
            res.warnings.append(f"{around}년 무렵(±5년) 회차만 표시합니다. 전체는 기준 연도를 빼고 다시 조회하세요.")
            entries = near
        else:
            res.warnings.append(f"{around}년 무렵(±5년)에는 해당 변경이 없어 전체 회차를 표시합니다.")
    res.timeline = entries


def _anchor_index(vs: list[VersionRow], around: int | None) -> int:
    if not around:
        return len(vs) - 1
    idx = 0
    for i, v in enumerate(vs):
        if v.prom_date and v.prom_date <= date(around, 12, 31):
            idx = i
    return idx


def _run_article(app, res: HistoryResult, vs: list[VersionRow], article: str, around: int | None):
    conn = app.db
    jo = parse_jo_text(article) or (article if article.isdigit() and len(article) == 6 else None)
    if not jo:
        raise HistoryError(f"조 번호를 읽지 못했습니다: '{article}' (예: 제9조, 제10조의2)")
    ai = _anchor_index(vs, around)
    arts = [None] * len(vs)
    arts[ai] = _load_arts(conn, vs[ai].mst)
    start = arts[ai].get(jo)
    if start is None or start.deleted:
        when = f"{vs[ai].prom_date} 공포 회차" if around else "현행"
        raise HistoryError(f"{when}에 {jo_label(jo)}가 없습니다.")
    res.warnings.append(f"기준: {vs[ai].prom_date} 공포 회차(제{vs[ai].prom_no_int}호)의 {start.label()}")
    entries: dict[int, TimelineEntry] = {}

    def entry(i: int) -> TimelineEntry:
        if i not in entries:
            entries[i] = _make_entry(conn, vs[i])
        return entries[i]

    # 뒤로: i 회차의 조문이 i-1 회차의 어느 조문이었나
    cur = start
    for i in range(ai, 0, -1):
        arts[i - 1] = arts[i - 1] or _load_arts(conn, vs[i - 1].mst)
        prev_art, score, basis = _follow(arts[i - 1], cur)
        if prev_art is None:
            e = entry(i)
            e.changes.append(_diff(None, cur, "신설"))
            cur = None
            break
        if prev_art.jo != cur.jo:
            entry(i).moves.append(Move("이동", [prev_art.jo], [cur.jo], [round(score, 2)], basis))
        if not _same(prev_art.text, cur.text):
            entry(i).changes.append(_diff(prev_art, cur, "개정" if prev_art.jo == cur.jo else "이동", round(score, 2)))
        cur = prev_art
    if cur is not None:  # 첫 회차까지 이어짐
        e = entry(0)
        e.baseline = True
        e.changes.append(_diff(None, cur, "신설" if vs[0].rev_kind in ("제정", "폐지제정") else "키워드 등장"))
        if e.changes[-1].change_type == "키워드 등장":
            e.changes[-1].change_type = "수록 시작"
    # 앞으로: i 회차 조문이 i+1 회차의 어느 조문이 되었나
    cur = start
    for i in range(ai, len(vs) - 1):
        arts[i + 1] = arts[i + 1] or _load_arts(conn, vs[i + 1].mst)
        nxt, score, basis = _follow_forward(arts[i + 1], cur)
        if nxt is None or nxt.deleted:
            entry(i + 1).changes.append(_diff(cur, nxt, "삭제"))
            break
        if nxt.jo != cur.jo:
            entry(i + 1).moves.append(Move("이동", [cur.jo], [nxt.jo], [round(score, 2)], basis))
        if not _same(nxt.text, cur.text):
            entry(i + 1).changes.append(_diff(cur, nxt, "개정" if nxt.jo == cur.jo else "이동", round(score, 2)))
        cur = nxt
    res.timeline = [e for e in entries.values() if e.changes or e.moves]
