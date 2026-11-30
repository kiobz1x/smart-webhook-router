"""Aplicação principal FastAPI do smart-webhook-router."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import check_db_connection, get_db, init_db
from app.repository import get_recent_messages, save_message
from app.router_service import route_message
from app.schemas import HealthResponse, WebhookRequest, WebhookResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Inicializa recursos essenciais no startup da aplicação."""
    init_db()
    yield


app = FastAPI(
    title="smart-webhook-router",
    description="Microsserviço de roteamento inteligente de webhooks em 3 camadas (regras, LLM e fallback).",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse, tags=["Health"])
def health_check(db: Session = Depends(get_db)) -> HealthResponse | JSONResponse:
    """Verifica a saúde do serviço e a conectividade com o banco SQLite."""
    if check_db_connection(db):
        return HealthResponse(status="ok", database="connected")

    payload = HealthResponse(status="degraded", database="disconnected")
    return JSONResponse(status_code=503, content=payload.model_dump())


@app.post("/webhook", response_model=WebhookResponse, tags=["Webhook"])
async def handle_webhook(
    payload: WebhookRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WebhookResponse:
    """Processa uma mensagem recebida via webhook usando roteamento em 3 camadas."""
    started_at = time.perf_counter()

    history = get_recent_messages(
        db=db,
        session_id=payload.session_id,
        limit=settings.context_history_limit,
    )

    reply, route_used = await route_message(
        message=payload.message,
        history=history,
        settings=settings,
    )

    save_message(
        db=db,
        session_id=payload.session_id,
        channel=payload.channel,
        role="user",
        content=payload.message,
        route_used=None,
    )
    save_message(
        db=db,
        session_id=payload.session_id,
        channel=payload.channel,
        role="assistant",
        content=reply,
        route_used=route_used,
    )

    latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    return WebhookResponse(
        session_id=payload.session_id,
        reply=reply,
        route_used=route_used,
        latency_ms=latency_ms,
    )
