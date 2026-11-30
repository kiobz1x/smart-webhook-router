"""Schemas Pydantic para validação de entrada e resposta da API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

RouteType = Literal["rule", "llm", "fallback"]


class WebhookRequest(BaseModel):
    """Payload de entrada do endpoint POST /webhook."""

    session_id: str = Field(..., min_length=1, max_length=128, description="ID único da sessão.")
    channel: str = Field(..., min_length=1, max_length=64, description="Canal de origem da mensagem.")
    message: str = Field(..., min_length=1, max_length=4000, description="Conteúdo da mensagem.")

    @field_validator("session_id", "channel", "message")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        """Remove espaços extras e rejeita strings vazias."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("O campo não pode ser vazio ou conter apenas espaços.")
        return cleaned


class WebhookResponse(BaseModel):
    """Payload de resposta do endpoint POST /webhook."""

    session_id: str = Field(..., description="ID da sessão processada.")
    reply: str = Field(..., description="Resposta gerada para o usuário.")
    route_used: RouteType = Field(..., description="Camada de roteamento utilizada.")
    latency_ms: float = Field(..., ge=0.0, description="Latência total de processamento em ms.")


class HealthResponse(BaseModel):
    """Payload de resposta do endpoint GET /health."""

    status: Literal["ok", "degraded"]
    database: Literal["connected", "disconnected"]
