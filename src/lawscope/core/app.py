"""구성요소 조립(설정·DB·HTTP·키·LLM·수집기). CLI와 웹 UI가 함께 쓴다."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from .config import Config, load_config
from .http import HttpClient
from .keys import KeyStore
from .llm_client import LLMClient
from .store import open_db


@dataclass
class App:
    config: Config
    use_keyring: bool = True
    _extra: dict = field(default_factory=dict)

    @cached_property
    def db(self):
        return open_db(self.config.db_path)

    @cached_property
    def keys(self) -> KeyStore:
        return KeyStore(self.config.env_file, use_keyring=self.use_keyring)

    @cached_property
    def http(self) -> HttpClient:
        return HttpClient(
            self.db,
            self.config.data_dir / "raw",
            timeout_s=float(self.config.get("http.timeout_s")),
            max_retries=int(self.config.get("http.max_retries")),
            min_interval_s=self.config.get("http.min_interval_s"),
        )

    @cached_property
    def llm(self) -> LLMClient:
        return LLMClient(self.db, self.config.logs_dir, self.config.get("llm"), self.keys.get)

    @cached_property
    def assembly(self):
        from ..collectors.assembly import AssemblyClient

        return AssemblyClient(self.http, self.keys.get("ASSEMBLY_API_KEY"),
                              daily_call_cap=int(self.config.get("assembly.daily_call_cap")))

    @cached_property
    def moleg(self):
        from ..collectors.moleg import MolegClient

        return MolegClient(self.http, self.keys.get("MOLEG_OC"))

    def search_index(self, model: str | None = None):
        from .embed import get_encoder
        from .search import SearchIndex

        name = model or self.config.get("embedding.korean_model")
        enc = get_encoder(name, self.config.get("embedding.device"), int(self.config.get("embedding.batch_size")))
        s = self.config.get("search")
        return SearchIndex(self.db, enc, rrf_k=s["rrf_k"], candidate_k=s["candidate_k"],
                           chunk_max_sents=s["chunk_max_sents"], chunk_max_chars=s["chunk_max_chars"])


def make_app(home=None, use_keyring: bool = True) -> App:
    return App(load_config(home), use_keyring=use_keyring)
