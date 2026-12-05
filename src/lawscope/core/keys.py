"""인증키 조회·저장·점검 (PLAN §6.1, SETUP_KEYS.md).

조회 순서: OS 키체인(Windows 자격 증명 관리자) → 환경변수 → .env 파일.
키 값은 로그·출력에 쓰지 않는다(마스킹).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

SERVICE = "lawscope"


@dataclass(frozen=True)
class KeySpec:
    name: str
    label: str
    affects: tuple[str, ...]
    url: str
    group: str = "core"  # core | llm


KEY_SPECS: tuple[KeySpec, ...] = (
    KeySpec("ASSEMBLY_API_KEY", "국회 열린국회정보 API 키",
            ("M1 의안 수집·검색", "M2 근거 의안 연결"), "https://open.assembly.go.kr"),
    KeySpec("MOLEG_OC", "법제처 Open API 인증값(OC)", ("M2 개정 이력·신구 조문 대비",), "https://open.law.go.kr"),
    KeySpec("ANTHROPIC_API_KEY", "Claude API 키", ("의안 요약", "개정 내용 설명"),
            "https://platform.claude.com/keys/api-keys", "llm"),
    KeySpec("OPENAI_API_KEY", "OpenAI API 키", ("의안 요약", "개정 내용 설명"),
            "https://platform.openai.com/api-keys", "llm"),
    KeySpec("GEMINI_API_KEY", "Gemini API 키", ("의안 요약", "개정 내용 설명"),
            "https://aistudio.google.com/apikey", "llm"),
)
SPEC_BY_NAME = {s.name: s for s in KEY_SPECS}


@dataclass
class KeyStatus:
    spec: KeySpec
    present: bool
    origin: str | None  # keyring | env | dotenv
    masked: str | None


def mask(value: str) -> str:
    if len(value) <= 6:
        return "*" * len(value)
    return value[:3] + "*" * (len(value) - 5) + value[-2:]


class KeyStore:
    def __init__(self, env_file: Path | None, use_keyring: bool = True):
        self.env_file = Path(env_file) if env_file else None
        self.use_keyring = use_keyring

    def _keyring_get(self, name: str) -> str | None:
        if not self.use_keyring:
            return None
        try:
            import keyring

            return keyring.get_password(SERVICE, name)
        except Exception:
            return None

    def lookup(self, name: str) -> tuple[str | None, str | None]:
        v = self._keyring_get(name)
        if v:
            return v, "keyring"
        v = os.environ.get(name)
        if v:
            return v, "env"
        if self.env_file and self.env_file.exists():
            v = dotenv_values(self.env_file).get(name)
            if v:
                return v, "dotenv"
        return None, None

    def get(self, name: str) -> str | None:
        return self.lookup(name)[0]

    def set(self, name: str, value: str, backend: str = "keyring") -> str:
        value = value.strip()
        if backend == "keyring":
            import keyring

            keyring.set_password(SERVICE, name, value)
            return "keyring"
        if backend == "env":
            if not self.env_file:
                raise ValueError(".env 경로가 없습니다")
            lines = self.env_file.read_text(encoding="utf-8").splitlines() if self.env_file.exists() else []
            lines = [ln for ln in lines if not ln.startswith(f"{name}=")]
            lines.append(f"{name}={value}")
            self.env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return "dotenv"
        raise ValueError(f"알 수 없는 저장 위치: {backend}")

    def status(self) -> list[KeyStatus]:
        out = []
        for spec in KEY_SPECS:
            v, origin = self.lookup(spec.name)
            out.append(KeyStatus(spec, bool(v), origin, mask(v) if v else None))
        return out

    def missing_messages(self, llm_provider_key: str | None = None) -> list[str]:
        """누락된 키 때문에 제한되는 기능 안내 문구."""
        msgs = []
        for st in self.status():
            if st.present:
                continue
            if st.spec.group == "llm" and st.spec.name != llm_provider_key:
                continue
            msgs.append(f"{st.spec.label}가 없어 다음 기능이 제한됩니다: {', '.join(st.spec.affects)} (발급: {st.spec.url})")
        return msgs
