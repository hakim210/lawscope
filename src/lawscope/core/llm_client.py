"""외부 LLM 호출의 단일 진입점 (PLAN §6.1, §8, PROMPT §3.1).

- 허용 용도: summary, translate, decompose, explain. 그 밖은 거부.
- 첫 사용 전 고지 확인(질의문이 외부로 전송됨)을 요구한다.
- 보낸 내용 전문을 logs/llm/<날짜>/<id>.json에 남긴다.
- 월 예산 상한: 이번 달 비용 + 이번 호출 예상 비용 > 상한이면 BudgetExceeded.
- 공급사: anthropic | openai | gemini (설정으로 교체).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

from .store import get_meta, set_meta

ALLOWED_PURPOSES = frozenset({"summary", "translate", "decompose", "explain", "select"})

PROVIDER_KEY = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}

NOTICE_VERSION = "2"  # 문구에서 전송 범위가 바뀌면 올린다 → 다시 확인받음
NOTICE_TEXT = (
    "안내: LawScope는 의안 요약과 개정 내용 설명을 위해 공개된 의안 제안이유·법령 조문 텍스트를 "
    "선택한 LLM 공급사(Anthropic/OpenAI/Google)로 전송합니다. "
    "해외 법령 검색에서는 입력한 질의와 이를 나눈 하위 항목을 LLM 공급사로 보내 외국어 검색어를 만들고, "
    "그 검색어로 Lexifina의 global-law 서비스(global-law.lexifina.com)에서 해외 법령을 찾습니다. "
    "의안 검색어, 업무 문서, 인증키는 전송하지 않습니다. 전송 내용은 이 PC의 logs/llm 폴더에만 기록됩니다."
)


class LLMError(RuntimeError):
    pass


class PurposeNotAllowed(LLMError):
    pass


class LLMUnavailable(LLMError):
    """키가 없거나 공급사를 쓸 수 없음."""


class NoticeNotAcknowledged(LLMError):
    pass


class BudgetExceeded(LLMError):
    pass


class LLMRefused(LLMError):
    pass


@dataclass
class ProviderReply:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    stop_reason: str | None = None


class ProviderAdapter(Protocol):
    def call(self, model: str, system: str, user: str, max_tokens: int) -> ProviderReply: ...


class AnthropicAdapter:
    # Sonnet 5.5에는 서버 측 거절 대체(fallbacks)를 기본으로 켠다. Haiku 5.5는 서버 측 대체 없음.
    FALLBACK_MODELS = {"claude-sonnet-5-5"}

    def __init__(self, api_key: str, effort: str = "low"):
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=3)
        self.effort = effort

    def call(self, model: str, system: str, user: str, max_tokens: int) -> ProviderReply:
        kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort},
        )
        if model in self.FALLBACK_MODELS:
            resp = self.client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            )
        else:
            resp = self.client.messages.create(**kwargs)
        if resp.stop_reason == "refusal":
            raise LLMRefused("Claude가 요청을 거절했습니다(stop_reason=refusal).")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return ProviderReply(text, resp.usage.input_tokens, resp.usage.output_tokens, resp.stop_reason)


class OpenAIAdapter:
    def __init__(self, api_key: str):
        import openai

        self.client = openai.OpenAI(api_key=api_key, max_retries=3)

    def call(self, model: str, system: str, user: str, max_tokens: int) -> ProviderReply:
        resp = self.client.responses.create(model=model, instructions=system, input=user, max_output_tokens=max_tokens)
        usage = resp.usage
        return ProviderReply(
            resp.output_text,
            usage.input_tokens if usage else None,
            usage.output_tokens if usage else None,
            getattr(resp, "status", None),
        )


class GeminiAdapter:
    def __init__(self, api_key: str):
        from google import genai
        from google.genai import types

        self.types = types
        self.client = genai.Client(api_key=api_key)

    def call(self, model: str, system: str, user: str, max_tokens: int) -> ProviderReply:
        resp = self.client.models.generate_content(
            model=model,
            contents=user,
            config=self.types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens),
        )
        um = resp.usage_metadata
        return ProviderReply(
            resp.text or "",
            um.prompt_token_count if um else None,
            um.candidates_token_count if um else None,
        )


ADAPTERS: dict[str, Callable[[str], ProviderAdapter]] = {
    "anthropic": AnthropicAdapter,
    "openai": OpenAIAdapter,
    "gemini": GeminiAdapter,
}


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float
    log_id: str
    budget_warning: bool = False


@dataclass
class BudgetStatus:
    month: str
    spent_usd: float
    budget_usd: float

    @property
    def ratio(self) -> float:
        return self.spent_usd / self.budget_usd if self.budget_usd else 1.0


class LLMClient:
    def __init__(
        self,
        conn: sqlite3.Connection,
        logs_dir: Path,
        llm_config: dict,
        key_getter: Callable[[str], str | None],
        adapter_factories: dict[str, Callable[[str], ProviderAdapter]] | None = None,
        now: Callable[[], datetime] = datetime.now,
        lock: threading.RLock | None = None,
    ):
        self.conn = conn
        self.logs_dir = Path(logs_dir)
        self.cfg = llm_config
        self.key_getter = key_getter
        self.factories = adapter_factories or ADAPTERS
        self._adapters: dict[str, ProviderAdapter] = {}
        self._now = now
        self.lock = lock or threading.RLock()  # 여러 스레드에서 요약을 만들 때 DB 접근 직렬화

    # ---- 고지 ----
    def notice_acknowledged(self) -> bool:
        with self.lock:
            return (get_meta(self.conn, "llm_notice_ack") is not None
                    and get_meta(self.conn, "llm_notice_version") == NOTICE_VERSION)

    def acknowledge_notice(self) -> None:
        with self.lock:
            set_meta(self.conn, "llm_notice_ack", self._now().isoformat(timespec="seconds"))
            set_meta(self.conn, "llm_notice_version", NOTICE_VERSION)

    # ---- 예산 ----
    def budget_status(self) -> BudgetStatus:
        month = self._now().strftime("%Y-%m")
        with self.lock:
            row = self.conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM llm_log WHERE month=?", (month,)).fetchone()
        return BudgetStatus(month, float(row[0]), float(self.cfg.get("monthly_budget_usd", 20.0)))

    def _price(self, model: str) -> tuple[float, float]:
        p = self.cfg.get("prices", {}).get(model)
        if not p:
            raise LLMError(f"모델 '{model}'의 단가가 설정(llm.prices)에 없습니다. 예산 계산을 위해 단가를 넣어 주세요.")
        return float(p[0]), float(p[1])

    def estimate_cost(self, model: str, input_chars: int, output_tokens: int) -> float:
        pin, pout = self._price(model)
        # 보수적 가정: 한국어 1자 ≈ 1토큰 (PLAN §8.2)
        return (input_chars * pin + output_tokens * pout) / 1_000_000

    # ---- 호출 ----
    def available(self, provider: str | None = None) -> bool:
        provider = provider or self.cfg.get("provider", "anthropic")
        return bool(self.key_getter(PROVIDER_KEY[provider]))

    def _adapter(self, provider: str) -> ProviderAdapter:
        with self.lock:
            return self._adapter_locked(provider)

    def _adapter_locked(self, provider: str) -> ProviderAdapter:
        if provider not in self._adapters:
            if provider not in self.factories:
                raise LLMUnavailable(f"지원하지 않는 공급사: {provider}")
            key = self.key_getter(PROVIDER_KEY[provider])
            if not key:
                raise LLMUnavailable(f"{PROVIDER_KEY[provider]}가 없어 LLM 기능(요약·설명)을 쓸 수 없습니다.")
            self._adapters[provider] = self.factories[provider](key)
        return self._adapters[provider]

    def complete(
        self,
        purpose: str,
        system: str,
        user: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        max_tokens: int = 4000,
        expected_output_tokens: int = 600,
    ) -> LLMResult:
        if purpose not in ALLOWED_PURPOSES:
            raise PurposeNotAllowed(f"허용되지 않은 LLM 용도: {purpose} (허용: {sorted(ALLOWED_PURPOSES)})")
        if not self.notice_acknowledged():
            raise NoticeNotAcknowledged("LLM 전송 고지를 먼저 확인해야 합니다. `lawscope setup`을 실행하세요.")
        provider = provider or self.cfg.get("provider", "anthropic")
        model = model or self.cfg["models"][provider][purpose]

        status = self.budget_status()
        est = self.estimate_cost(model, len(system) + len(user), expected_output_tokens)
        if status.spent_usd + est > status.budget_usd:
            raise BudgetExceeded(
                f"이번 달 LLM 예산 상한(${status.budget_usd:.2f})에 도달했습니다(사용 ${status.spent_usd:.4f})."
            )
        adapter = self._adapter(provider)

        now = self._now()
        log_id = now.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8]
        folder = self.logs_dir / "llm" / now.strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{log_id}.json"
        record = {"id": log_id, "ts": now.isoformat(timespec="seconds"), "provider": provider, "model": model,
                  "purpose": purpose, "request": {"system": system, "user": user, "max_tokens": max_tokens}}
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

        ok = False
        reply: ProviderReply | None = None
        try:
            reply = adapter.call(model, system, user, max_tokens)
            ok = True
        except Exception as e:
            record["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            pin, pout = self._price(model)
            if reply and reply.input_tokens is not None and reply.output_tokens is not None:
                cost = (reply.input_tokens * pin + reply.output_tokens * pout) / 1_000_000
            elif reply:
                cost = est
            else:
                cost = 0.0
            if reply:
                record["response"] = {"text": reply.text, "input_tokens": reply.input_tokens,
                                      "output_tokens": reply.output_tokens, "stop_reason": reply.stop_reason}
            record["cost_usd"] = cost
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            self.lock.acquire()
            try:
                self._insert_log(log_id, record, now, provider, model, purpose, system, user, reply, cost, ok, path)
            finally:
                self.lock.release()

        after = self.budget_status()
        return LLMResult(
            text=reply.text, provider=provider, model=model, input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens, cost_usd=cost, log_id=log_id,
            budget_warning=after.ratio >= float(self.cfg.get("warn_ratio", 0.8)),
        )

    def _insert_log(self, log_id, record, now, provider, model, purpose, system, user, reply, cost, ok, path) -> None:
            self.conn.execute(
                """INSERT INTO llm_log(id, ts, month, provider, model, purpose, input_chars, output_chars,
                     input_tokens, output_tokens, cost_usd, ok, request_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (log_id, record["ts"], now.strftime("%Y-%m"), provider, model, purpose, len(system) + len(user),
                 len(reply.text) if reply else 0, reply.input_tokens if reply else None,
                 reply.output_tokens if reply else None, cost, int(ok), str(path)),
            )
            self.conn.commit()


def sdk_error_note(what: str, e: Exception) -> str:
    """공급사 SDK 예외를 사용자용 문구로. 요청 한도(429)는 잠시 후 다시 하면 되므로 따로 안내한다."""
    msg = str(e)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "rate" in msg.lower():
        return f"{what} 실패: LLM 요청 한도 초과(무료 등급 분당 한도 등) — 잠시 후 다시 조회하면 이어서 채웁니다"
    return f"{what} 실패: {type(e).__name__}"
