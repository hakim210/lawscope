"""M2 수집: 법령 연혁, 회차별 조문, 선행법 계보 (PLAN §10-1~3).

- 연혁: 법제처 eflaw+LID (시행일 단위 행을 법령일련번호로 묶음)
- 조문: 회차별 본문 전체를 한 번씩 받아 law_articles에 저장(HTTP 캐시도 남음)
- 계보: 제정·전부개정 회차 부칙의 "…법은 이를 폐지한다"에 나온 법률 중
  마지막 연혁이 '타법폐지'이고 그 공포번호가 이 회차 공포번호와 같은 것만 선행법으로 잇는다(규칙 일치).
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from ..collectors._util import norm_prom_no
from ..collectors.moleg import abolished_law_names, amending_law_from_version, normalize_article_text, parse_articles
from ..core.models import LawVersion

ProgressFn = Callable[[str, int, int], None]


@dataclass
class VersionRow:
    law_id: str
    mst: str
    law_name: str
    prom_date: date | None
    prom_no: str | None
    eff_date: date | None
    rev_kind: str | None
    amending_law: str | None = None
    fetched: bool = False

    @property
    def prom_no_int(self) -> int | None:
        return norm_prom_no(self.prom_no)


def _d(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def _row(r) -> VersionRow:
    return VersionRow(law_id=r["law_id"], mst=r["mst"], law_name=r["law_name"] or "", prom_date=_d(r["prom_date"]),
                      prom_no=r["prom_no"], eff_date=_d(r["eff_date"]), rev_kind=r["rev_kind"],
                      amending_law=r["amending_law"], fetched=bool(r["articles_fetched_at"]))


def stored_versions(conn, law_id: str) -> list[VersionRow]:
    rows = conn.execute("SELECT * FROM law_versions WHERE law_id=? ORDER BY prom_date, prom_no, mst", (law_id,)).fetchall()
    return [_row(r) for r in rows]


def sync_versions(app, law_id: str, *, max_age_s: float = 86400) -> list[VersionRow]:
    """연혁 목록을 받아 저장한다. 하루 지난 목록은 새로 받는다(새 개정 반영)."""
    versions: list[LawVersion] = app.moleg.list_versions(law_id, max_age_s=max_age_s)
    with app.db_lock:
        for v in versions:
            app.db.execute(
                """INSERT INTO law_versions(mst, law_id, law_name, prom_date, prom_no, eff_date, rev_kind, raw_json)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(mst) DO UPDATE SET law_id=excluded.law_id, law_name=excluded.law_name,
                     prom_date=excluded.prom_date, prom_no=excluded.prom_no, eff_date=excluded.eff_date,
                     rev_kind=excluded.rev_kind""",
                (v.mst, v.law_id, v.law_name, v.prom_date.isoformat() if v.prom_date else None, v.prom_no,
                 v.eff_date.isoformat() if v.eff_date else None, v.rev_kind,
                 json.dumps({"sources": [s.label() for s in v.sources]}, ensure_ascii=False)),
            )
        app.db.commit()
    return stored_versions(app.db, law_id)


def fetch_articles(app, v: VersionRow) -> int:
    """한 회차의 본문을 받아 조문을 저장한다. 이미 받았으면 건너뛴다. 저장한 조문 수를 돌려준다."""
    if v.fetched:
        return 0
    # 공포 기준 본문(target=law&MST): 그 공포로 바뀐 조문이 들어 있다. eflaw+efYd(시행일 기준)로 받으면
    # 먼저 공포되고 나중에 시행되는 개정이 다른 회차에 섞여 들어간다.
    law, _src = app.moleg.get_version(v.mst)
    arts = parse_articles(law, v.law_id, v.mst)
    amender = amending_law_from_version(law).value if v.rev_kind == "타법개정" else None
    now = datetime.now().isoformat(timespec="seconds")
    rows = []
    seen: set[str] = set()
    for seq, a in enumerate(arts):
        if a.kind and a.kind != "조문":  # 편·장·절 제목("전문")은 조문 번호가 겹치므로 제외
            continue
        if not a.jo_code or a.jo_code in seen:
            continue
        seen.add(a.jo_code)
        full = a.full_text()
        rows.append((v.mst, a.jo_code, a.article_no, a.branch_no, a.title, normalize_article_text(full),
                     json.dumps({"text": full, "moved_from": a.moved_from.value, "moved_to": a.moved_to.value},
                                ensure_ascii=False), seq, a.kind))
    with app.db_lock:
        app.db.execute("DELETE FROM law_articles WHERE mst=?", (v.mst,))
        app.db.executemany(
            """INSERT INTO law_articles(mst, jo_code, article_no, branch_no, title, text_norm, raw_json, seq, kind)
               VALUES(?,?,?,?,?,?,?,?,?)""", rows)
        app.db.execute("UPDATE law_versions SET articles_fetched_at=?, amending_law=? WHERE mst=?", (now, amender, v.mst))
        app.db.commit()
    v.fetched, v.amending_law = True, amender
    return len(rows)


def fetch_all_articles(app, versions: list[VersionRow], *, workers: int = 4, progress: ProgressFn | None = None,
                       label: str = "조문") -> None:
    todo = [v for v in versions if not v.fetched]
    total = len(versions)
    done = total - len(todo)
    if progress:
        progress(label, done, total)
    if not todo:
        return
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for _ in ex.map(lambda v: fetch_articles(app, v), todo):
            done += 1
            if progress:
                progress(label, done, total)


@dataclass
class Lineage:
    law_id: str
    law_name: str
    successor_id: str | None
    link_prom_no: str | None
    basis: str

    @property
    def confirmed(self) -> bool:
        return (self.law_id, self.successor_id) in confirmed_links()


def confirmed_links() -> set[tuple[str, str]]:
    """data/lineage_confirmed.toml: 사용자가 확인한 (선행법, 후속법) 법령ID 쌍."""
    import tomllib
    from importlib.resources import files

    try:
        data = tomllib.loads(files("lawscope").joinpath("data/lineage_confirmed.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    return {(x["predecessor"], x["successor"]) for x in data.get("link", [])}


def find_predecessors(app, law_id: str, versions: list[VersionRow]) -> list[Lineage]:
    """제정·전부개정·폐지제정 회차의 부칙에서 폐지된 법률을 찾아 규칙에 맞는 것만 선행법으로 돌려준다."""
    cached = app.db.execute("SELECT predecessor_law_id, link_prom_no, basis FROM law_lineage WHERE successor_law_id=?",
                            (law_id,)).fetchall()
    if cached:
        out = []
        for r in cached:
            if r["basis"] == "없음":
                continue
            name = app.db.execute("SELECT law_name FROM law_versions WHERE law_id=? ORDER BY prom_date DESC LIMIT 1",
                                  (r["predecessor_law_id"],)).fetchone()
            out.append(Lineage(r["predecessor_law_id"], name[0] if name else r["predecessor_law_id"], law_id,
                               r["link_prom_no"], r["basis"]))
        return out
    out: list[Lineage] = []
    for v in versions:
        if v.rev_kind not in ("제정", "전부개정", "폐지제정"):
            continue
        law, _ = app.moleg.get_version(v.mst)
        for name in abolished_law_names(law):
            for cand in app.moleg.search_law_ids(name):
                if cand["law_id"] == law_id:
                    continue
                pv = sync_versions(app, cand["law_id"])
                last = pv[-1] if pv else None
                if last and last.rev_kind == "타법폐지" and last.prom_no_int == v.prom_no_int:
                    basis = (f"{v.law_name} 부칙(제{v.prom_no_int}호)이 '{name}' 폐지를 규정하고, "
                             f"{name}의 마지막 연혁이 타법폐지(제{last.prom_no_int}호, {last.prom_date})로 공포번호 일치")
                    out.append(Lineage(cand["law_id"], name, law_id, v.prom_no, basis))
    with app.db_lock:
        for ln in out:
            app.db.execute("INSERT OR REPLACE INTO law_lineage(predecessor_law_id, successor_law_id, link_prom_no, basis, confirmed) "
                           "VALUES(?,?,?,?,0)", (ln.law_id, law_id, ln.link_prom_no, ln.basis))
        if not out:  # 확인했지만 없음 → 다시 찾지 않도록 기록
            app.db.execute("INSERT OR REPLACE INTO law_lineage(predecessor_law_id, successor_law_id, link_prom_no, basis, confirmed) "
                           "VALUES('-', ?, NULL, '없음', 0)", (law_id,))
        app.db.commit()
    return out
