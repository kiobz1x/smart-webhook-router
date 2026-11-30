"""Motor de roteamento em 3 camadas: regras determinísticas, LLM assíncrona e fallback."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence

import httpx

from app.config import Settings
from app.models import MessageRecord
from app.schemas import RouteType

logger = logging.getLogger(__name__)

RULE_KEYWORDS: tuple[str, ...] = ("atendente", "humano", "suporte")
RULE_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(keyword) for keyword in RULE_KEYWORDS) + r")\b",
    flags=re.IGNORECASE,
)

RULE_REPLY = (
    "Entendi que você deseja falar com nossa equipe de atendimento humano. "
    "Estou encaminhando sua solicitação para um atendente disponível agora mesmo."
)

FALLBACK_REPLY = (
    "No momento estou com uma instabilidade temporária para processar sua solicitação. "
    "Por favor, tente novamente em alguns instantes ou digite 'suporte' para falar com um atendente."
)


def _normalize_text(text: str) -> str:
    """Remove acentos e normaliza o texto para correspondência determinística."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower()


def match_deterministic_rule(message: str) -> str | None:
    """Camada 1: verifica palavras-chave determinísticas sem acionar a LLM."""
    if RULE_PATTERN.search(_normalize_text(message)):
        return RULE_REPLY
    return None


def build_llm_messages(
    *,
    message: str,
    history: Sequence[MessageRecord],
    system_prompt: str,
) -> list[dict[str, str]]:
    """Monta a lista de mensagens no formato OpenAI Chat Completions."""
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for record in history:
        messages.append({"role": record.role, "content": record.content})
    messages.append({"role": "user", "content": message})
    return messages


async def call_llm(messages: list[dict[str, str]], settings: Settings) -> str:
    """Camada 2: executa chamada assíncrona para API compatível com OpenAI/Ollama."""
    endpoint = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"

    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": 0.3,
    }

    timeout = httpx.Timeout(settings.llm_timeout_seconds)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(endpoint, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("Resposta da LLM sem campo 'choices' válido.")

    message_obj = choices[0].get("message", {})
    content = message_obj.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Resposta da LLM sem conteúdo textual.")

    return content.strip()


async def route_message(
    *,
    message: str,
    history: Sequence[MessageRecord],
    settings: Settings,
) -> tuple[str, RouteType]:
    """Executa o roteamento em 3 camadas garantindo resposta segura sem erro 500."""
    # Camada 1: Regras determinísticas
    rule_reply = match_deterministic_rule(message)
    if rule_reply is not None:
        return rule_reply, "rule"

    # Camada 2: Chamada assíncrona à LLM com contexto
    llm_messages = build_llm_messages(
        message=message,
        history=history,
        system_prompt=settings.system_prompt,
    )
    try:
        llm_reply = await call_llm(llm_messages, settings)
        return llm_reply, "llm"
    except httpx.TimeoutException:
        logger.warning(
            "Timeout ao chamar LLM após %.2fs (model=%s). Acionando fallback.",
            settings.llm_timeout_seconds,
            settings.llm_model,
        )
    except httpx.HTTPError as exc:
        logger.warning("Erro HTTP ao chamar LLM: %s. Acionando fallback.", exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Erro inesperado ao processar resposta da LLM: %s. Acionando fallback.", exc)

    # Camada 3: Fallback automático seguro
    return FALLBACK_REPLY, "fallback"
