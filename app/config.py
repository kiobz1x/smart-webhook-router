"""Configurações da aplicação carregadas via variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_SYSTEM_PROMPT = (
    "Você é um assistente virtual objetivo, educado e prestativo. "
    "Responda em português de forma clara e concisa usando o contexto da conversa."
)


@dataclass(frozen=True, slots=True)
class Settings:
    """Configurações tipadas do microsserviço."""

    database_url: str
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_timeout_seconds: float
    context_history_limit: int
    system_prompt: str

    @classmethod
    def from_env(cls) -> Settings:
        """Carrega configurações a partir das variáveis de ambiente."""
        return cls(
            database_url=os.getenv("DATABASE_URL", "sqlite:///./data/webhook_router.db"),
            llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"),
            llm_model=os.getenv("LLM_MODEL", "llama3.2"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "5.0")),
            context_history_limit=int(os.getenv("CONTEXT_HISTORY_LIMIT", "6")),
            system_prompt=os.getenv("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT),
        )


def get_settings() -> Settings:
    """Retorna a instância atual de configurações."""
    return Settings.from_env()
