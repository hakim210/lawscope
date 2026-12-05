from lawscope.core.embed import HashEncoder
from lawscope.core.search import DocInput, Filters, SearchIndex, chunk_sentences
from lawscope.core.tokenize_ko import split_sentences, squash_ws, tokenize

DOCS = [
    DocInput("A", "비례대표 국회의원 후보자 추천 시 여성을 홀수 순번에 추천하도록 함. 정당의 후보자 추천 절차를 정비함.", 21, 20200610),
    DocInput("B", "선거운동 기간 중 확성장치 사용 시간을 제한함. 야간 소음 피해를 줄이려는 것임.", 21, 20210105),
    DocInput("C", "지방자치단체의 예산 편성 절차를 개선함. 주민참여예산을 확대함.", 22, 20240901),
    DocInput("D", "■ 제안이유\n\n이 改正法律案은 選擧를 公正하게 하려는 것임.\n\n가. 투표관리관을 둠.", 13, 19900101),
]


def make(db):
    idx = SearchIndex(db, HashEncoder(64), chunk_max_sents=2, chunk_max_chars=200)
    stats = idx.index_documents("bill", DOCS)
    assert stats.docs == 4 and stats.chunks >= 4
    return idx


def test_tokenize_drops_particles():
    toks = tokenize("여성을 홀수 순번에 추천하도록 함")
    assert "여성" in toks and "을" not in toks
    assert any(t.startswith("추천") for t in toks)


def test_split_sentences_returns_original_substrings():
    text = DOCS[3].text
    sents = split_sentences(text)
    assert sents and all(s in squash_ws(text) for s in sents)
    # 문장 중간 줄바꿈은 이어 붙인다
    assert split_sentences("선거구는 국회의원\n선거구로 한다. 둘째 문장이다.") == ["선거구는 국회의원 선거구로 한다.", "둘째 문장이다."]


def test_chunk_spans():
    assert chunk_sentences(["a"] * 7, 3, 1000) == [(0, 3), (3, 6), (6, 7)]
    assert chunk_sentences(["x" * 10, "y" * 10], 5, 15) == [(0, 1), (1, 2)]


def test_hybrid_search_ranks_relevant_first(db):
    idx = make(db)
    hits = idx.search("여성 비례대표 후보 순번", "bill", top_k=3)
    assert hits[0].doc_key == "A"
    assert hits[0].bm25_rank == 1
    assert 0 < hits[0].relevance <= 100


def test_filters_by_group_and_date(db):
    idx = make(db)
    hits = idx.search("선거", "bill", filters=Filters(grp_in=[13]))
    assert {h.doc_key for h in hits} <= {"D"}
    hits = idx.search("확성장치 선거운동", "bill", filters=Filters(day_from=20210101, day_to=20211231))
    assert [h.doc_key for h in hits] == ["B"]
    hits = idx.search("선거운동", "bill", filters=Filters(allowed_keys={"C"}))
    assert all(h.doc_key == "C" for h in hits)


def test_evidence_sentences_are_verbatim(db):
    idx = make(db)
    ev = idx.select_evidence("여성 홀수 순번", "bill", "A", k=1)
    assert ev and ev[0].text in DOCS[0].text
    assert "여성" in ev[0].text


def test_reindex_replaces_chunks(db):
    idx = make(db)
    before = db.execute("SELECT COUNT(*) FROM chunks WHERE doc_key='A'").fetchone()[0]
    idx.index_documents("bill", [DocInput("A", "완전히 새로운 내용.", 21, 20200610)])
    after = db.execute("SELECT COUNT(*) FROM chunks WHERE doc_key='A'").fetchone()[0]
    assert after == 1 and before >= 1
    assert db.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0] == db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]


def test_model_mismatch_detected(db):
    make(db)
    import pytest
    from lawscope.core.search import IndexModelMismatch

    with pytest.raises(IndexModelMismatch):
        SearchIndex(db, HashEncoder(32))


def test_int8_is_default_and_float32_supported(db):
    from lawscope.core.store import get_meta

    idx = make(db)
    assert idx.vec_storage == "int8" and get_meta(db, "vec_storage") == "int8"
    blob = db.execute("SELECT embedding FROM chunks_vec LIMIT 1").fetchone()[0]
    assert len(blob) == 64  # int8: 차원당 1바이트


def test_convert_float32_to_int8_keeps_ranking(db):
    from lawscope.core.store import get_meta

    idx = SearchIndex(db, HashEncoder(64), chunk_max_sents=2, chunk_max_chars=200, vec_storage="float32")
    idx.index_documents("bill", DOCS)
    before = [h.doc_key for h in idx.search("여성 비례대표 후보 순번", "bill", top_k=4)]
    n_chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    seen = []
    assert idx.convert_vec_storage("int8", progress=lambda d, t: seen.append((d, t)), batch=2) == n_chunks
    assert seen[-1] == (n_chunks, n_chunks)
    assert get_meta(db, "vec_storage") == "int8"
    assert db.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0] == n_chunks
    # 다시 열면 저장된 형식(int8)을 따른다
    idx2 = SearchIndex(db, HashEncoder(64), vec_storage="float32")
    assert idx2.vec_storage == "int8"
    assert [h.doc_key for h in idx2.search("여성 비례대표 후보 순번", "bill", top_k=4)][0] == before[0]
    ev = idx2.select_evidence("여성 홀수 순번", "bill", "A", k=1)
    assert ev and ev[0].text in DOCS[0].text
    assert idx2.convert_vec_storage("int8") == 0


def test_legacy_index_without_storage_meta_is_float32(db):
    idx = SearchIndex(db, HashEncoder(64), vec_storage="float32")
    idx.index_documents("bill", DOCS[:1])
    db.execute("DELETE FROM meta WHERE key='vec_storage'")
    assert SearchIndex(db, HashEncoder(64)).vec_storage == "float32"
