"""설정 로딩.

우선순위: 기본값 < lawscope.toml < 환경변수(LAWSCOPE_HOME).
데이터·로그 위치는 LAWSCOPE_HOME(기본: 현재 작업 폴더) 아래 data/, logs/.
"""

from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "paths": {"data_dir": "data", "logs_dir": "logs", "db_file": "lawscope.sqlite"},
    "http": {
        "timeout_s": 30.0,
        "max_retries": 5,
        # provider별 최소 호출 간격(초). 공식 한도가 미확인이므로 보수적으로 둔다.
        "min_interval_s": {"assembly": 0.05, "moleg": 0.2, "default": 0.2},
    },
    "assembly": {"daily_call_cap": 150000, "workers": 4},
    "embedding": {"korean_model": "snowflake-ko", "device": "auto", "batch_size": 32,
                  "backend": "auto", "onnx_dir": "data/onnx/snowflake-ko-int8",
                  "vec_storage": "int8"},
    "search": {"rrf_k": 60, "candidate_k": 200, "chunk_max_chars": 1200, "chunk_max_sents": 5},
    "llm": {
        "provider": "anthropic",
        "monthly_budget_usd": 20.0,
        "warn_ratio": 0.8,
        # 용도별 모델 (PLAN §8.1). 공급사별로 정의.
        "models": {
            "anthropic": {
                "summary": "claude-haiku-5-5",
                "explain": "claude-haiku-5-5",
                "decompose": "claude-haiku-5-5",
                "select": "claude-haiku-5-5",
                "translate": "claude-sonnet-5-5",
            },
            "openai": {
                "summary": "gpt-6-luna",
                "explain": "gpt-6-luna",
                "decompose": "gpt-6-luna",
                "select": "gpt-6-luna",
                "translate": "gpt-6.1-terra",
            },
            "gemini": {
                "summary": "gemini-3.1-flash-lite",
                "explain": "gemini-3.1-flash-lite",
                "decompose": "gemini-3.1-flash-lite",
                "select": "gemini-3.1-flash-lite",
                "translate": "gemini-3.5-flash-lite",
            },
        },
        # USD / 1M tokens (api_notes §6.2, 2026-12-05). 예산 계산용.
        "prices": {
            "claude-haiku-5-5": [0.10, 0.50],
            "claude-sonnet-5-5": [2.0, 10.0],
            "gpt-6-luna": [0.10, 0.50],
            "gpt-5-nano": [0.05, 0.40],
            "gpt-6.1-terra": [1.0, 5.0],
            "gemini-3.1-flash-lite": [0.25, 1.50],
            "gemini-3.5-flash-lite": [0.30, 2.50],
        },
    },
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Config:
    home: Path
    values: dict[str, Any] = field(default_factory=dict)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.values
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    @property
    def data_dir(self) -> Path:
        return self.home / self.get("paths.data_dir")

    @property
    def logs_dir(self) -> Path:
        return self.home / self.get("paths.logs_dir")

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.get("paths.db_file")

    @property
    def env_file(self) -> Path:
        return self.home / ".env"


def load_config(home: str | Path | None = None, overrides: dict | None = None) -> Config:
    home_path = Path(home or os.environ.get("LAWSCOPE_HOME") or Path.cwd()).resolve()
    values = copy.deepcopy(DEFAULTS)
    toml_file = home_path / "lawscope.toml"
    if toml_file.exists():
        with toml_file.open("rb") as f:
            values = _deep_merge(values, tomllib.load(f))
    if overrides:
        values = _deep_merge(values, overrides)
    return Config(home=home_path, values=values)
