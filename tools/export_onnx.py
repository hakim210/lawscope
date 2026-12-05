"""임베딩 모델을 ONNX(int8 동적 양자화)로 변환 — 사무용 PC의 질의 인코딩용 (PLAN §2.1).

- torch.onnx.export로 트랜스포머 본체(last_hidden_state)를 내보내고, 풀링·정규화는 실행 측에서 한다.
- 풀링 방식은 sentence-transformers 모델의 Pooling 설정에서 읽는다(추측하지 않음).
- 변환 후 PyTorch 결과와 코사인 유사도를 비교해 정확도 손실을 기록한다.

사용: python tools/export_onnx.py snowflake-ko
결과: data/onnx/<model>-int8/{model.onnx, tokenizer.json, lawscope_model.json, check.json}
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lawscope.core.embed import MODELS  # noqa: E402

SAMPLES = [
    "여성 비례대표후보 순번",
    "선거관리위원회 위원장의 자격과 임기",
    "현행법은 비례대표 국회의원 후보자를 추천하는 경우 그 후보자 중 100분의 50 이상을 여성으로 추천하도록 하고 있음.",
    "이 改正法律案은 選擧를 公正하게 하려는 것임.",
]


class Body(torch.nn.Module):
    def __init__(self, hf_model):
        super().__init__()
        self.m = hf_model

    def forward(self, input_ids, attention_mask):
        return self.m(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state


def main(key: str) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from sentence_transformers import SentenceTransformer

    spec = MODELS[key]
    st = SentenceTransformer(spec.hf_id, device="cpu")
    pool = st[1]
    cfg = getattr(pool, "get_config_dict", lambda: {})()
    mode = cfg.get("pooling_mode")  # sentence-transformers 6.x
    if mode is None:  # 이전 버전 형식
        mode = "cls" if cfg.get("pooling_mode_cls_token") else ("mean" if cfg.get("pooling_mode_mean_tokens") else None)
    pooling = {"cls": "cls", "mean": "mean"}.get(mode)
    if pooling is None:
        raise SystemExit(f"지원하지 않는 풀링 설정: {cfg}")
    hf = st[0].auto_model.eval()
    tokenizer = st[0].tokenizer

    work = ROOT / "data" / "onnx" / f"{key}-fp32"
    out = ROOT / "data" / "onnx" / f"{key}-int8"
    for d in (work, out):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    enc = tokenizer(["예시 문장입니다"], return_tensors="pt")
    torch.onnx.export(
        Body(hf), (enc["input_ids"], enc["attention_mask"]), str(work / "model.onnx"),
        input_names=["input_ids", "attention_mask"], output_names=["last_hidden_state"],
        dynamic_axes={"input_ids": {0: "b", 1: "s"}, "attention_mask": {0: "b", 1: "s"},
                      "last_hidden_state": {0: "b", 1: "s"}},
        opset_version=17, dynamo=False,
    )
    quantize_dynamic(str(work / "model.onnx"), str(out / "model.onnx"), weight_type=QuantType.QInt8)
    tokenizer.save_pretrained(str(work / "tok"))
    shutil.copy2(work / "tok" / "tokenizer.json", out / "tokenizer.json")
    meta = {"name": key, "hf_id": spec.hf_id, "dim": spec.dim, "pooling": pooling,
            "query_prefix": spec.query_prefix, "doc_prefix": spec.doc_prefix, "max_length": spec.max_seq_length}
    (out / "lawscope_model.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 정확도 확인: PyTorch(fp32) vs ONNX(int8)
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ref = st.encode([spec.query_prefix + s for s in SAMPLES], normalize_embeddings=True)
    sess = ort.InferenceSession(str(out / "model.onnx"), providers=["CPUExecutionProvider"])
    tok = Tokenizer.from_file(str(out / "tokenizer.json"))
    tok.enable_padding()
    tok.enable_truncation(spec.max_seq_length)
    e = tok.encode_batch([spec.query_prefix + s for s in SAMPLES])
    ids = np.array([x.ids for x in e], dtype=np.int64)
    mask = np.array([x.attention_mask for x in e], dtype=np.int64)
    h = sess.run(None, {"input_ids": ids, "attention_mask": mask})[0]
    if pooling == "cls":
        v = h[:, 0]
    else:
        m = mask[..., None].astype(np.float32)
        v = (h * m).sum(1) / m.sum(1)
    v = v / np.linalg.norm(v, axis=1, keepdims=True)
    cos = (v * ref).sum(1)
    check = {"cosine_vs_fp32": [round(float(c), 4) for c in cos], "min": round(float(cos.min()), 4),
             "onnx_mb": round((out / "model.onnx").stat().st_size / 1e6, 1)}
    (out / "check.json").write_text(json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(work)
    print(json.dumps({**meta, **check}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
