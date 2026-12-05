"""하이브리드 검색 엔진: BM25(FTS5, Kiwi 토큰) + 임베딩(sqlite-vec), RRF 결합 (PLAN §7).

문서 → 문장 분리 → 3~5문장 청크 → (FTS 토큰, 벡터) 저장.
근거 문장은 원문 문장 중에서만 고른다(LLM 생성 문장 금지).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, Sequence

import numpy as np
import sqlite_vec

from .embed import Encoder
from .models import EvidenceSentence
from .store import get_meta, set_meta
from .tokenize_ko import fts_query, hanja_to_hangul, split_sentences, tokenize, tokens_for_index


class IndexModelMismatch(RuntimeError):
    pass


@dataclass
class DocInput:
    doc_key: str
    text: str
    grp: int | None = None  # 예: 국회 대수
    day: int | None = None  # 예: 제안일 YYYYMMDD


@dataclass
class Hit:
    doc_key: str
    score: float  # RRF 점수
    relevance: float  # 0~100 정규화
    bm25_rank: int | None
    vec_rank: int | None
    best_chunk_id: int | None
    vec_similarity: float | None = None


@dataclass
class Filters:
    grp_in: Sequence[int] | None = None
    day_from: int | None = None
    day_to: int | None = None
    allowed_keys: set[str] | None = None


@dataclass
class IndexStats:
    docs: int = 0
    chunks: int = 0
    seconds: float = 0.0
    skipped_empty: int = 0
    extra: dict = field(default_factory=dict)


def chunk_sentences(sents: Sequence[str], max_sents: int, max_chars: int) -> list[tuple[int, int]]:
    """문장 목록을 (start, end) 구간들로 묶는다. end는 포함하지 않음."""
    spans: list[tuple[int, int]] = []
    start = 0
    size = 0
    for i, s in enumerate(sents):
        n = len(s)
        if i > start and (i - start >= max_sents or size + n > max_chars):
            spans.append((start, i))
            start, size = i, 0
        size += n
    if start < len(sents):
        spans.append((start, len(sents)))
    return spans


class SearchIndex:
    def __init__(
        self,
        conn: sqlite3.Connection,
        encoder: Encoder,
        *,
        rrf_k: int = 60,
        candidate_k: int = 200,
        chunk_max_sents: int = 5,
        chunk_max_chars: int = 1200,
    ):
        self.conn = conn
        self.encoder = encoder
        self.rrf_k = rrf_k
        self.candidate_k = candidate_k
        self.chunk_max_sents = chunk_max_sents
        self.chunk_max_chars = chunk_max_chars
        self._ensure_vec_table()

    # ---------- 스키마 ----------
    def _ensure_vec_table(self) -> None:
        model = get_meta(self.conn, "vec_model")
        if model is None:
            self.conn.execute(
                f"""CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(
                      chunk_id integer primary key,
                      embedding float[{self.encoder.dim}] distance_metric=cosine,
                      doc_type text partition key,
                      grp integer,
                      day integer)"""
            )
            set_meta(self.conn, "vec_model", self.encoder.name)
            set_meta(self.conn, "vec_dim", str(self.encoder.dim))
        elif model != self.encoder.name:
            raise IndexModelMismatch(
                f"인덱스는 '{model}' 모델로 만들어졌습니다. 현재 인코더 '{self.encoder.name}'와 다릅니다. "
                "같은 모델을 쓰거나 인덱스를 다시 만드세요."
            )

    # ---------- 색인 ----------
    def _delete_doc(self, doc_type: str, doc_key: str) -> None:
        ids = [r[0] for r in self.conn.execute(
            "SELECT chunk_id FROM chunks WHERE doc_type=? AND doc_key=?", (doc_type, doc_key))]
        if ids:
            self.conn.executemany("DELETE FROM chunks_vec WHERE chunk_id=?", [(i,) for i in ids])
            self.conn.executemany("DELETE FROM chunks WHERE chunk_id=?", [(i,) for i in ids])

    def index_documents(
        self,
        doc_type: str,
        docs: Iterable[DocInput],
        *,
        batch_docs: int = 256,
        progress: Callable[[int], None] | None = None,
    ) -> IndexStats:
        t0 = datetime.now()
        stats = IndexStats()
        batch: list[DocInput] = []

        def flush() -> None:
            if not batch:
                return
            chunk_rows: list[tuple] = []
            texts: list[str] = []
            now = datetime.now().isoformat(timespec="seconds")
            for d in batch:
                self._delete_doc(doc_type, d.doc_key)
                self.conn.execute(
                    """INSERT INTO documents(doc_type, doc_key, grp, day, text, indexed_at) VALUES(?,?,?,?,?,?)
                       ON CONFLICT(doc_type, doc_key) DO UPDATE SET grp=excluded.grp, day=excluded.day,
                         text=excluded.text, indexed_at=excluded.indexed_at""",
                    (doc_type, d.doc_key, d.grp, d.day, d.text, now),
                )
                sents = split_sentences(d.text)
                for ci, (a, b) in enumerate(chunk_sentences(sents, self.chunk_max_sents, self.chunk_max_chars)):
                    text = " ".join(sents[a:b])
                    chunk_rows.append((doc_type, d.doc_key, ci, a, b, text, tokens_for_index(text), d.grp, d.day))
                    texts.append(hanja_to_hangul(text))  # 임베딩 입력만 변환
            if texts:
                vecs = self.encoder.encode_docs(texts)
                for row, vec in zip(chunk_rows, vecs):
                    cur = self.conn.execute(
                        """INSERT INTO chunks(doc_type, doc_key, chunk_index, sent_start, sent_end, text, tokens_ko)
                           VALUES(?,?,?,?,?,?,?)""",
                        row[:7],
                    )
                    self.conn.execute(
                        "INSERT INTO chunks_vec(chunk_id, embedding, doc_type, grp, day) VALUES(?,?,?,?,?)",
                        (cur.lastrowid, sqlite_vec.serialize_float32(vec.tolist()), doc_type, row[7], row[8]),
                    )
            self.conn.commit()
            stats.docs += len(batch)
            stats.chunks += len(texts)
            if progress:
                progress(stats.docs)
            batch.clear()

        for d in docs:
            if not d.text or not d.text.strip():
                stats.skipped_empty += 1
                continue
            batch.append(d)
            if len(batch) >= batch_docs:
                flush()
        flush()
        stats.seconds = (datetime.now() - t0).total_seconds()
        return stats

    # ---------- 검색 ----------
    def _doc_filter_sql(self, f: Filters, alias: str) -> tuple[str, list]:
        sql, args = [], []
        if f.grp_in:
            sql.append(f"{alias}.grp IN ({','.join('?' * len(f.grp_in))})")
            args.extend(f.grp_in)
        if f.day_from is not None:
            sql.append(f"{alias}.day >= ?")
            args.append(f.day_from)
        if f.day_to is not None:
            sql.append(f"{alias}.day <= ?")
            args.append(f.day_to)
        return (" AND " + " AND ".join(sql)) if sql else "", args

    def _bm25(self, query: str, doc_type: str, f: Filters, k: int) -> list[tuple[int, str]]:
        q = fts_query(query)
        if not q:
            return []
        where, args = self._doc_filter_sql(f, "d")
        rows = self.conn.execute(
            f"""SELECT c.chunk_id, c.doc_key FROM chunks_fts
                JOIN chunks c ON c.chunk_id = chunks_fts.rowid
                JOIN documents d ON d.doc_type = c.doc_type AND d.doc_key = c.doc_key
                WHERE chunks_fts MATCH ? AND c.doc_type = ? {where}
                ORDER BY bm25(chunks_fts) LIMIT ?""",
            [q, doc_type, *args, k],
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def _vec(self, qvec: np.ndarray, doc_type: str, f: Filters, k: int) -> list[tuple[int, str, float]]:
        where, args = self._doc_filter_sql(f, "chunks_vec")
        knn = self.conn.execute(
            f"""SELECT chunk_id, distance FROM chunks_vec
                WHERE embedding MATCH ? AND k = ? AND doc_type = ? {where}""",
            [sqlite_vec.serialize_float32(qvec.tolist()), min(k, 4096), doc_type, *args],
        ).fetchall()
        if not knn:
            return []
        ids = [r[0] for r in knn]
        keys = dict(self.conn.execute(
            f"SELECT chunk_id, doc_key FROM chunks WHERE chunk_id IN ({','.join('?' * len(ids))})", ids
        ).fetchall())
        return [(cid, keys[cid], 1.0 - dist) for cid, dist in knn if cid in keys]

    def encode_query(self, query: str) -> np.ndarray:
        return self.encoder.encode_queries([query])[0]

    def search(self, query: str, doc_type: str, *, top_k: int = 20, filters: Filters | None = None,
               query_vec: np.ndarray | None = None) -> list[Hit]:
        f = filters or Filters()
        k = self.candidate_k if f.allowed_keys is None else self.candidate_k * 5
        bm = self._bm25(query, doc_type, f, k)
        qvec = query_vec if query_vec is not None else self.encode_query(query)
        vc = self._vec(qvec, doc_type, f, k)
        if f.allowed_keys is not None:
            bm = [x for x in bm if x[1] in f.allowed_keys]
            vc = [x for x in vc if x[1] in f.allowed_keys]

        bm_rank: dict[str, tuple[int, int]] = {}
        for cid, key in bm:
            if key not in bm_rank:
                bm_rank[key] = (len(bm_rank) + 1, cid)
        vec_rank: dict[str, tuple[int, int, float]] = {}
        for cid, key, sim in vc:
            if key not in vec_rank:
                vec_rank[key] = (len(vec_rank) + 1, cid, sim)

        max_score = 2.0 / (self.rrf_k + 1)
        hits: list[Hit] = []
        for key in set(bm_rank) | set(vec_rank):
            s = 0.0
            b = bm_rank.get(key)
            v = vec_rank.get(key)
            if b:
                s += 1.0 / (self.rrf_k + b[0])
            if v:
                s += 1.0 / (self.rrf_k + v[0])
            best = v[1] if v else (b[1] if b else None)
            hits.append(Hit(
                doc_key=key, score=s, relevance=round(100.0 * s / max_score, 1),
                bm25_rank=b[0] if b else None, vec_rank=v[0] if v else None,
                best_chunk_id=best, vec_similarity=round(v[2], 4) if v else None,
            ))
        hits.sort(key=lambda h: (-h.score, h.doc_key))
        return hits[:top_k]

    # ---------- 근거 문장 ----------
    def select_evidence(self, query: str, doc_type: str, doc_key: str, *, k: int = 2, max_chunks: int = 2,
                        query_vec: np.ndarray | None = None) -> list[EvidenceSentence]:
        row = self.conn.execute(
            "SELECT text FROM documents WHERE doc_type=? AND doc_key=?", (doc_type, doc_key)).fetchone()
        if not row:
            return []
        sents = split_sentences(row[0])
        if not sents:
            return []
        chunks = self.conn.execute(
            "SELECT chunk_id, sent_start, sent_end FROM chunks WHERE doc_type=? AND doc_key=? ORDER BY chunk_index",
            (doc_type, doc_key),
        ).fetchall()
        qvec = query_vec if query_vec is not None else self.encode_query(query)
        # 문서 안에서 질의와 가까운 청크를 저장된 벡터로 고른다
        scored_chunks = []
        for cid, a, b in chunks:
            blob = self.conn.execute("SELECT embedding FROM chunks_vec WHERE chunk_id=?", (cid,)).fetchone()
            sim = float(np.frombuffer(blob[0], dtype=np.float32) @ qvec) if blob else 0.0
            scored_chunks.append((sim, a, b))
        scored_chunks.sort(reverse=True)
        idxs: list[int] = []
        for _, a, b in scored_chunks[:max_chunks]:
            idxs.extend(range(a, min(b, len(sents))))
        if not idxs:
            idxs = list(range(len(sents)))
        cand = [sents[i] for i in idxs]
        svecs = self.encoder.encode_docs([hanja_to_hangul(c) for c in cand])
        sem = svecs @ qvec
        qtok = set(tokenize(query))
        out = []
        for i, s, sv in zip(idxs, cand, sem):
            lex = (len(qtok & set(tokenize(s))) / len(qtok)) if qtok else 0.0
            out.append(EvidenceSentence(text=s, doc_key=doc_key, sentence_index=i, score=round(0.7 * float(sv) + 0.3 * lex, 4)))
        out.sort(key=lambda e: -e.score)
        return out[:k]
