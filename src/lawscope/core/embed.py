"""임베딩 인코더 (PLAN §2.1).

- 쿼리와 문서는 반드시 같은 모델로 인코딩한다(인덱스 메타에 모델 이름을 기록하고 검사).
- 모델별 접두어 규칙은 모델 카드 기준(api_notes §5.1).
- sentence-transformers/torch는 선택 의존성이므로 지연 import.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol, Sequence

import numpy as np


@dataclass(frozen=True)
class ModelSpec:
    key: str
    hf_id: str
    dim: int
    query_prefix: str = ""
    doc_prefix: str = ""
    max_seq_length: int = 1024


MODELS: dict[str, ModelSpec] = {
    # 모델 카드: 쿼리에만 "query: " 접두어, 학습 시 1300토큰 상한
    "snowflake-ko": ModelSpec("snowflake-ko", "dragonkue/snowflake-arctic-embed-l-v2.0-ko", 1024, "query: ", "", 1024),
    "kure-v1": ModelSpec("kure-v1", "nlpai-lab/KURE-v1", 1024, "", "", 1024),
    "bge-m3": ModelSpec("bge-m3", "BAAI/bge-m3", 1024, "", "", 1024),
    # 모델 카드: "query: " / "passage: " 접두어 필수, 512토큰
    "e5-small": ModelSpec("e5-small", "intfloat/multilingual-e5-small", 384, "query: ", "passage: ", 512),
}


class Encoder(Protocol):
    name: str
    dim: int

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray: ...

    def encode_docs(self, texts: Sequence[str]) -> np.ndarray: ...


class SentenceTransformerEncoder:
    def __init__(self, spec: ModelSpec, device: str = "auto", batch_size: int = 32):
        from sentence_transformers import SentenceTransformer  # 지연 import

        if device == "auto":
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:  # pragma: no cover
                device = "cpu"
        self.spec = spec
        self.name = spec.key
        self.dim = spec.dim
        self.device = device
        self.batch_size = batch_size
        self.model = SentenceTransformer(spec.hf_id, device=device)
        self.model.max_seq_length = spec.max_seq_length
        if device == "cuda":
            self.model.half()

    def _encode(self, texts: Sequence[str], prefix: str) -> np.ndarray:
        arr = self.model.encode(
            [prefix + t for t in texts],
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return arr.astype(np.float32)

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, self.spec.query_prefix)

    def encode_docs(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, self.spec.doc_prefix)


class OnnxEncoder:
    """ONNX(int8) 인코더 — PyTorch 없는 PC용. tools/export_onnx.py가 만든 폴더를 읽는다.

    풀링·접두어는 폴더의 lawscope_model.json을 따른다. 이름(name)은 원본 모델 키와 같아서
    GPU에서 만든 색인과 함께 쓸 수 있다(정확도 차이는 PLAN §2.2 참고).
    """

    def __init__(self, model_dir, threads: int | None = None):
        import json
        from pathlib import Path

        import onnxruntime as ort
        from tokenizers import Tokenizer

        d = Path(model_dir)
        self.meta = json.loads((d / "lawscope_model.json").read_text(encoding="utf-8"))
        self.name = self.meta["name"]
        self.dim = int(self.meta["dim"])
        so = ort.SessionOptions()
        if threads:
            so.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(str(d / "model.onnx"), so, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(int(self.meta.get("max_length", 512)))
        self.tok.enable_padding()

    def _encode(self, texts: Sequence[str], prefix: str, batch: int = 16) -> np.ndarray:
        out = []
        for i in range(0, len(texts), batch):
            enc = self.tok.encode_batch([prefix + t for t in texts[i : i + batch]])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feeds["token_type_ids"] = np.zeros_like(ids)
            h = self.sess.run(None, {k: v for k, v in feeds.items() if k in self.inputs})[0]
            if self.meta.get("pooling") == "cls":
                v = h[:, 0]
            else:
                m = mask[..., None].astype(np.float32)
                v = (h * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        return np.concatenate(out).astype(np.float32) if out else np.zeros((0, self.dim), np.float32)

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, self.meta.get("query_prefix", ""))

    def encode_docs(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, self.meta.get("doc_prefix", ""))


class HashEncoder:
    """테스트용 결정적 인코더(문자 bigram 해시). 의미 검색 품질은 없다."""

    def __init__(self, dim: int = 64):
        self.name = f"hash-{dim}"
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        s = text.replace(" ", "")
        for i in range(max(len(s) - 1, 1)):
            h = int(hashlib.md5(s[i : i + 2].encode("utf-8")).hexdigest(), 16)
            v[h % self.dim] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)

    def encode_docs(self, texts: Sequence[str]) -> np.ndarray:
        return self.encode_queries(texts)


_cache: dict[tuple[str, str], Encoder] = {}


def torch_available() -> bool:
    try:
        import sentence_transformers  # noqa: F401
        import torch  # noqa: F401

        return True
    except ImportError:
        return False


def get_encoder(name: str, device: str = "auto", batch_size: int = 32, onnx_dir=None, backend: str = "auto") -> Encoder:
    """backend: auto(torch 있으면 torch, 없으면 onnx) | torch | onnx."""
    if name.startswith("hash"):
        dim = int(name.split("-")[1]) if "-" in name else 64
        return HashEncoder(dim)
    if name not in MODELS:
        raise ValueError(f"알 수 없는 임베딩 모델: {name} (가능: {', '.join(MODELS)})")
    use_onnx = backend == "onnx" or (backend == "auto" and not torch_available())
    key = (name, "onnx" if use_onnx else device)
    if key not in _cache:
        if use_onnx:
            if not onnx_dir:
                raise RuntimeError("PyTorch가 없어 ONNX 모델 폴더가 필요합니다(embedding.onnx_dir).")
            _cache[key] = OnnxEncoder(onnx_dir)
        else:
            _cache[key] = SentenceTransformerEncoder(MODELS[name], device=device, batch_size=batch_size)
    return _cache[key]
