"""모듈 간에 주고받는 공통 데이터 구조 (PLAN §4).

원칙: 번호·날짜 필드는 원천 데이터에서 읽은 값 그대로 둔다. LLM이 만들거나 고치지 않는다.
모든 값은 상태(Status)와 출처(Source)를 함께 가질 수 있다.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field as PField

T = TypeVar("T")


class Status(str, Enum):
    OK = "정상"
    UNVERIFIED = "미확인"  # 연결 실패, 또는 원천에 값이 없음
    NONE = "없음"  # 규정 부재
    ERROR = "오류"  # 수집·파싱 실패
    NA = "해당 없음"  # 예: 의결되지 않은 의안의 의결날짜


class Source(BaseModel):
    provider: str
    endpoint: str
    params: dict[str, Any] = PField(default_factory=dict)  # 키는 제거된 상태
    fetched_at: datetime
    raw_ref: str | None = None  # 원본 보관 경로

    def label(self) -> str:
        return f"{self.provider}:{self.endpoint} ({self.fetched_at:%Y-%m-%d %H:%M})"


class Field(BaseModel, Generic[T]):
    """값 + 상태 + 출처. 값이 없을 때는 상태로 이유를 남긴다."""

    value: T | None = None
    status: Status = Status.OK
    note: str | None = None
    source: Source | None = None

    @classmethod
    def ok(cls, value: T, source: Source | None = None) -> "Field[T]":
        return cls(value=value, status=Status.OK, source=source)

    @classmethod
    def missing(cls, status: Status = Status.UNVERIFIED, note: str | None = None) -> "Field[T]":
        return cls(value=None, status=status, note=note)

    def display(self) -> str:
        if self.status == Status.OK and self.value is not None:
            return str(self.value)
        return self.status.value + (f"({self.note})" if self.note else "")


class EvidenceSentence(BaseModel):
    text: str  # 원문 그대로 (LLM 생성 문장 금지)
    doc_key: str
    sentence_index: int
    score: float


class Bill(BaseModel):
    bill_id: str
    bill_no: str
    age: int | None = None
    name: str
    proposer_kind: str | None = None  # "의원" | "정부" | "위원장"
    proposer_text: str | None = None
    rep_proposer: str | None = None
    co_proposer_count: Field[int] = PField(default_factory=Field.missing)
    propose_date: date | None = None
    committee: str | None = None
    stage: Field[str] = PField(default_factory=Field.missing)
    stage_basis: str | None = None  # 단계 판정에 쓴 원천 필드
    plenary_result: Field[str] = PField(default_factory=Field.missing)
    plenary_date: Field[date] = PField(default_factory=Field.missing)
    prom_date: Field[date] = PField(default_factory=Field.missing)
    prom_no: Field[str] = PField(default_factory=Field.missing)
    prom_law_name: str | None = None
    alt_bill_no: Field[str] = PField(default_factory=Field.missing)
    summary_text: Field[str] = PField(default_factory=Field.missing)
    link_url: str | None = None
    sources: list[Source] = PField(default_factory=list)


class LawVersion(BaseModel):
    law_id: str
    mst: str  # 법령일련번호
    law_name: str
    prom_date: date | None = None
    prom_no: str | None = None
    eff_date: date | None = None
    rev_kind: str | None = None  # 제개정구분명
    is_other_law_amendment: bool = False
    amending_law_name: Field[str] = PField(default_factory=Field.missing)
    sources: list[Source] = PField(default_factory=list)


class Item(BaseModel):
    no: str | None = None
    text: str = ""
    subitems: list["Item"] = PField(default_factory=list)


class Paragraph(BaseModel):
    no: str | None = None
    text: str = ""
    items: list[Item] = PField(default_factory=list)


class Article(BaseModel):
    law_id: str
    mst: str
    jo_code: str | None = None  # 6자리 (조 4 + 가지 2)
    article_no: str | None = None
    branch_no: str | None = None
    kind: str | None = None  # 법제처 "조문여부": "조문" | "전문"(편장절 제목)
    title: str | None = None
    text: str = ""
    paragraphs: list[Paragraph] = PField(default_factory=list)
    moved_from: Field[str] = PField(default_factory=Field.missing)
    moved_to: Field[str] = PField(default_factory=Field.missing)

    def full_text(self) -> str:
        parts = [self.text]
        for p in self.paragraphs:
            parts.append(p.text)
            for it in p.items:
                parts.append(it.text)
                parts.extend(s.text for s in it.subitems)
        return "\n".join(x for x in parts if x)


ChangeType = Literal["신설", "삭제", "개정", "이동", "분리", "통합", "키워드 등장", "키워드 소멸"]


class DiffSegment(BaseModel):
    op: Literal["equal", "insert", "delete"]
    text: str


class ArticleChange(BaseModel):
    article_key: str
    from_mst: str | None
    to_mst: str
    change_type: ChangeType
    old_text: str | None = None
    new_text: str | None = None
    diff: list[DiffSegment] = PField(default_factory=list)


class ForeignProvision(BaseModel):
    """M3(후순위)용 구조. 지금은 정의만 둔다."""

    country: str
    jurisdiction_level: Literal["federal", "state", "constitution", "eu", "national"]
    law_title_original: str
    law_title_ko: Field[str] = PField(default_factory=Field.missing)
    provision_number: Field[str] = PField(default_factory=Field.missing)
    text_original: str
    text_ko: Field[str] = PField(default_factory=Field.missing)
    warnings: list[str] = PField(default_factory=list)
    sources: list[Source] = PField(default_factory=list)
