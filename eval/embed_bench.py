"""임베딩 모델 비교 실험 (PLAN §2.1, 마일스톤 2).

정답 목록이 아직 없으므로 정확도(적중률)는 계산하지 않는다. 대신
  - 모델별 색인 시간·크기(GPU), 질의 지연(GPU/CPU)
  - 질의별 상위 10건 목록(사람이 관련성을 판정할 수 있게)
  - 모델 간 상위 10건 겹침
을 기록한다. 결과: eval/results/embed_bench_<날짜>.md (+ .json)

사용:
  python eval/embed_bench.py collect      # 비교용 코퍼스 수집(국회 API, 캐시됨)
  python eval/embed_bench.py run          # 모델별 색인·검색·측정
"""

from __future__ import annotations

import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lawscope.collectors._util import date_to_int, parse_date  # noqa: E402
from lawscope.core.app import make_app  # noqa: E402
from lawscope.core.embed import MODELS, SentenceTransformerEncoder, get_encoder  # noqa: E402
from lawscope.core.search import DocInput, SearchIndex  # noqa: E402
from lawscope.core.store import open_db  # noqa: E402

AGES = (20, 21, 22)
TOPIC_WORDS = ("선거", "정당", "정치자금", "국민투표", "주민투표")
N_DISTRACTORS = 3000
SEED = 20261205
MODEL_KEYS = ("snowflake-ko", "kure-v1", "bge-m3", "e5-small")
QUERIES = [
    "여성 비례대표후보 순번",
    "비례대표 의석 배분 방식 변경",
    "선거운동",
    "선거관리위원회 위원장의 자격과 임기",
    "투표관리관",
    "사전투표 절차",
    "정치자금 후원회 모금 한도",
]
BENCH_DIR = ROOT / "data" / "bench"
CORPUS = BENCH_DIR / "corpus.jsonl"


def collect() -> None:
    app = make_app(ROOT)
    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for age in AGES:
        n = 0
        for r, _ in app.assembly.list_bills(age):
            rows.append(r)
            n += 1
        print(f"{age}대 법률안 {n}건", flush=True)
    topical = [r for r in rows if any(w in (r.get("BILL_NAME") or "") for w in TOPIC_WORDS)]
    others = [r for r in rows if r not in topical]
    random.Random(SEED).shuffle(others)
    picked = topical + others[:N_DISTRACTORS]
    print(f"주제 관련(의안명 기준) {len(topical)}건 + 무관 표본 {N_DISTRACTORS}건 = {len(picked)}건", flush=True)
    missing = 0
    t0 = time.time()
    with CORPUS.open("w", encoding="utf-8") as f:
        for i, r in enumerate(picked, 1):
            text, _ = app.assembly.get_summary(r["BILL_NO"])
            if not text:
                missing += 1
            f.write(json.dumps({"bill_no": r["BILL_NO"], "name": r.get("BILL_NAME"), "age": int(r["AGE"]),
                                "propose_dt": r.get("PROPOSE_DT"), "topical": r in topical,
                                "summary": text}, ensure_ascii=False) + "\n")
            if i % 250 == 0:
                print(f"  제안이유 {i}/{len(picked)} ({time.time() - t0:.0f}s)", flush=True)
    print(f"완료. 제안이유 없음 {missing}건. 저장: {CORPUS}")


def load_corpus() -> list[dict]:
    return [json.loads(l) for l in CORPUS.read_text(encoding="utf-8").splitlines() if l.strip()]


def run() -> None:
    import torch

    corpus = [d for d in load_corpus() if d["summary"]]
    names = {d["bill_no"]: d["name"] for d in corpus}
    topical = {d["bill_no"] for d in corpus if d["topical"]}
    docs = [DocInput(d["bill_no"], d["summary"], d["age"], date_to_int(parse_date(d["propose_dt"]))) for d in corpus]
    total_chars = sum(len(d.text) for d in docs)
    results: dict = {"date": datetime.now().isoformat(timespec="seconds"), "n_docs": len(docs),
                     "total_chars": total_chars, "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
                     "models": {}}
    for key in MODEL_KEYS:
        print(f"\n=== {key} ({MODELS[key].hf_id})", flush=True)
        db_path = BENCH_DIR / f"{key}.sqlite"
        for p in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
            if p.exists():
                p.unlink()
        conn = open_db(db_path)
        t_load = time.time()
        enc = get_encoder(key, "cuda" if torch.cuda.is_available() else "cpu", batch_size=32)
        load_s = time.time() - t_load
        idx = SearchIndex(conn, enc)
        stats = idx.index_documents("bill", docs, progress=lambda n: print(f"  색인 {n}/{len(docs)}", flush=True) if n % 1024 == 0 else None)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size_mb = db_path.stat().st_size / 1e6
        per_query = {}
        lat_gpu = []
        for q in QUERIES:
            t = time.perf_counter()
            hits = idx.search(q, "bill", top_k=10)
            lat_gpu.append(time.perf_counter() - t)
            ev = idx.select_evidence(q, "bill", hits[0].doc_key, k=1) if hits else []
            per_query[q] = [{"bill_no": h.doc_key, "name": names.get(h.doc_key), "relevance": h.relevance,
                             "bm25_rank": h.bm25_rank, "vec_rank": h.vec_rank,
                             "topical_by_name": h.doc_key in topical} for h in hits]
            if ev:
                per_query[q][0]["evidence"] = ev[0].text
        # CPU 질의 인코딩 지연(사무용 PC 상황 근사: 질의 1건씩)
        cpu_enc = SentenceTransformerEncoder(MODELS[key], device="cpu")
        cpu_enc.encode_queries(["예열"])
        t = time.perf_counter()
        for q in QUERIES:
            cpu_enc.encode_queries([q])
        cpu_query_s = (time.perf_counter() - t) / len(QUERIES)
        # CPU 문서 인코딩 처리량(100건 표본)
        sample = [d.text[:1200] for d in docs[:100]]
        t = time.perf_counter()
        cpu_enc.encode_docs(sample)
        cpu_doc_per_s = len(sample) / (time.perf_counter() - t)
        del cpu_enc
        results["models"][key] = {
            "hf_id": MODELS[key].hf_id, "dim": MODELS[key].dim, "load_s": round(load_s, 1),
            "index_s": round(stats.seconds, 1), "chunks": stats.chunks, "db_mb": round(size_mb, 1),
            "query_s_gpu_mean": round(sum(lat_gpu) / len(lat_gpu), 3),
            "cpu_query_encode_s": round(cpu_query_s, 3), "cpu_doc_encode_per_s": round(cpu_doc_per_s, 1),
            "queries": per_query,
        }
        print(f"  색인 {stats.seconds:.0f}s, 청크 {stats.chunks}, DB {size_mb:.0f}MB, "
              f"CPU 질의 {cpu_query_s:.2f}s, CPU 문서 {cpu_doc_per_s:.1f}건/s", flush=True)
        conn.close()
        del enc
        from lawscope.core import embed as E

        E._cache.clear()
        torch.cuda.empty_cache()

    # 모델 간 상위 10 겹침
    overlap = {}
    for i, a in enumerate(MODEL_KEYS):
        for b in MODEL_KEYS[i + 1:]:
            vals = []
            for q in QUERIES:
                sa = {x["bill_no"] for x in results["models"][a]["queries"][q]}
                sb = {x["bill_no"] for x in results["models"][b]["queries"][q]}
                vals.append(len(sa & sb) / 10)
            overlap[f"{a}~{b}"] = round(sum(vals) / len(vals), 2)
    results["overlap_at_10"] = overlap
    out_dir = ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    (out_dir / f"embed_bench_{stamp}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / f"embed_bench_{stamp}.md").write_text(render_md(results), encoding="utf-8")
    print(f"\n결과: {out_dir / f'embed_bench_{stamp}.md'}")


def render_md(r: dict) -> str:
    L = [f"# 임베딩 모델 비교 ({r['date']})", "",
         f"- 코퍼스: 제20~22대 법률안 제안이유 {r['n_docs']}건(의안명에 선거·정당·정치자금 등이 들어간 의안 전부 + 무관 의안 무작위 표본), 총 {r['total_chars']:,}자",
         f"- GPU: {r['gpu']}",
         "- **정확도는 계산하지 않았다**(정답 목록 없음). 아래 상위 10건 목록을 사람이 판정해야 한다.",
         "- '의안명 주제어'는 의안명에 주제어가 들어 있는지 표시한 것일 뿐 관련성 정답이 아니다.", "",
         "## 성능 요약", "",
         "| 모델 | 차원 | 색인(GPU) | 청크 | DB 크기 | 검색 지연(GPU) | CPU 질의 인코딩 | CPU 문서 인코딩 |",
         "|---|---|---|---|---|---|---|---|"]
    for k, m in r["models"].items():
        L.append(f"| {k} | {m['dim']} | {m['index_s']}s | {m['chunks']} | {m['db_mb']}MB | {m['query_s_gpu_mean']}s | "
                 f"{m['cpu_query_encode_s']}s | {m['cpu_doc_encode_per_s']}건/s |")
    L += ["", "## 모델 간 상위 10건 겹침(평균)", ""]
    L += [f"- {k}: {v}" for k, v in r["overlap_at_10"].items()]
    L += ["", "## 질의별 상위 10건", ""]
    first = next(iter(r["models"].values()))
    for q in first["queries"]:
        L += [f"### {q}", ""]
        for k, m in r["models"].items():
            L.append(f"**{k}**")
            L.append("")
            for i, h in enumerate(m["queries"][q], 1):
                mark = " ·의안명 주제어" if h["topical_by_name"] else ""
                L.append(f"{i}. {h['bill_no']} {h['name']} (관련도 {h['relevance']}, BM25 {h['bm25_rank']}, 벡터 {h['vec_rank']}){mark}")
            if m["queries"][q] and m["queries"][q][0].get("evidence"):
                L.append(f"   - 1위 근거 문장: “{m['queries'][q][0]['evidence']}”")
            L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    {"collect": collect, "run": run}[sys.argv[1]]()
