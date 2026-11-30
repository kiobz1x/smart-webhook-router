"""Suíte de testes automatizados para o microsserviço smart-webhook-router."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.router_service import FALLBACK_REPLY, RULE_REPLY


def _make_mock_response(
    status_code: int = 200,
    json_data: dict[str, Any] | None = None,
) -> MagicMock:
    """Cria um objeto de resposta mockado compatível com httpx.Response."""
    response = MagicMock(spec=httpx.Response)
    response.status_code = status_code
    response.json.return_value = json_data or {}

    if status_code >= 400:
        request = httpx.Request("POST", "http://mock-llm.local/v1/chat/completions")
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            f"HTTP {status_code}",
            request=request,
            response=response,
        )
    else:
        response.raise_for_status.return_value = None

    return response


@pytest.fixture()
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    """Fornece um TestClient com banco SQLite isolado por teste."""
    db_file = tmp_path / "test_webhook.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_engine,
        class_=Session,
    )

    test_settings = Settings(
        database_url=f"sqlite:///{db_file}",
        llm_base_url="http://mock-llm.local/v1",
        llm_model="gpt-4o-mini",
        llm_api_key="test-api-key",
        llm_timeout_seconds=5.0,
        context_history_limit=6,
        system_prompt="Você é um assistente de testes.",
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def test_health_check_returns_ok(client: TestClient) -> None:
    """GET /health deve validar a conexão com o SQLite e retornar 200."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


@pytest.mark.parametrize(
    "message",
    [
        "Quero falar com um atendente agora",
        "Preciso de um HUMANO por favor",
        "Pode me transferir para o suporte?",
    ],
)
def test_webhook_rule_route_skips_llm(client: TestClient, message: str) -> None:
    """Camada 1: palavras-chave determinísticas devem responder sem acionar a LLM."""
    with patch("app.router_service.httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        response = client.post(
            "/webhook",
            json={
                "session_id": "sess-rule-1",
                "channel": "whatsapp",
                "message": message,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "sess-rule-1"
    assert body["route_used"] == "rule"
    assert body["reply"] == RULE_REPLY
    assert isinstance(body["latency_ms"], float)
    assert body["latency_ms"] >= 0.0
    mock_post.assert_not_called()


def test_webhook_llm_route_success(client: TestClient) -> None:
    """Camada 2: mensagens comuns devem acionar a LLM via httpx e retornar route_used='llm'."""
    llm_payload = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "Olá! Posso ajudar com o status do seu pedido.",
                }
            }
        ]
    }
    mock_response = _make_mock_response(status_code=200, json_data=llm_payload)

    with patch(
        "app.router_service.httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=mock_response,
    ) as mock_post:
        response = client.post(
            "/webhook",
            json={
                "session_id": "sess-llm-1",
                "channel": "web",
                "message": "Qual é o horário de funcionamento?",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "sess-llm-1"
    assert body["route_used"] == "llm"
    assert body["reply"] == "Olá! Posso ajudar com o status do seu pedido."
    assert isinstance(body["latency_ms"], float)

    mock_post.assert_awaited_once()
    call_args = mock_post.await_args
    assert call_args.args[0] == "http://mock-llm.local/v1/chat/completions"
    assert call_args.kwargs["headers"]["Authorization"] == "Bearer test-api-key"
    assert call_args.kwargs["json"]["model"] == "gpt-4o-mini"


def test_webhook_fallback_on_llm_timeout(client: TestClient) -> None:
    """Camada 3: timeout da LLM deve acionar fallback seguro sem retornar erro 500."""
    with patch(
        "app.router_service.httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=httpx.ReadTimeout("Timeout excedido"),
    ) as mock_post:
        response = client.post(
            "/webhook",
            json={
                "session_id": "sess-timeout-1",
                "channel": "telegram",
                "message": "Me explique os planos disponíveis.",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "sess-timeout-1"
    assert body["route_used"] == "fallback"
    assert body["reply"] == FALLBACK_REPLY
    assert isinstance(body["latency_ms"], float)
    mock_post.assert_awaited_once()


def test_webhook_fallback_on_llm_http_error(client: TestClient) -> None:
    """Camada 3: erro HTTP 500 da LLM deve acionar fallback seguro sem retornar erro 500."""
    mock_error_response = _make_mock_response(status_code=500, json_data={"error": "internal"})

    with patch(
        "app.router_service.httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=mock_error_response,
    ) as mock_post:
        response = client.post(
            "/webhook",
            json={
                "session_id": "sess-error-1",
                "channel": "web",
                "message": "Como faço para cancelar minha assinatura?",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "sess-error-1"
    assert body["route_used"] == "fallback"
    assert body["reply"] == FALLBACK_REPLY
    mock_post.assert_awaited_once()


def test_webhook_persists_context_between_messages_in_same_session(client: TestClient) -> None:
    """Deve persistir mensagens no SQLite e enviar o histórico da sessão na chamada seguinte."""
    first_llm_response = _make_mock_response(
        status_code=200,
        json_data={"choices": [{"message": {"role": "assistant", "content": "Prazer, Ana!"}}]},
    )
    second_llm_response = _make_mock_response(
        status_code=200,
        json_data={"choices": [{"message": {"role": "assistant", "content": "Seu nome é Ana."}}]},
    )

    with patch(
        "app.router_service.httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=[first_llm_response, second_llm_response],
    ) as mock_post:
        resp_1 = client.post(
            "/webhook",
            json={
                "session_id": "sess-ctx-42",
                "channel": "whatsapp",
                "message": "Oi, meu nome é Ana.",
            },
        )
        resp_2 = client.post(
            "/webhook",
            json={
                "session_id": "sess-ctx-42",
                "channel": "whatsapp",
                "message": "Qual é o meu nome?",
            },
        )

    assert resp_1.status_code == 200
    assert resp_1.json()["reply"] == "Prazer, Ana!"

    assert resp_2.status_code == 200
    assert resp_2.json()["reply"] == "Seu nome é Ana."
    assert mock_post.await_count == 2

    second_call_messages = mock_post.await_args_list[1].kwargs["json"]["messages"]
    assert second_call_messages == [
        {"role": "system", "content": "Você é um assistente de testes."},
        {"role": "user", "content": "Oi, meu nome é Ana."},
        {"role": "assistant", "content": "Prazer, Ana!"},
        {"role": "user", "content": "Qual é o meu nome?"},
    ]


def test_webhook_limits_context_to_last_six_messages(client: TestClient) -> None:
    """Deve recuperar no máximo as últimas 6 mensagens da sessão como contexto."""
    responses = [
        _make_mock_response(
            status_code=200,
            json_data={"choices": [{"message": {"role": "assistant", "content": f"Resp {i}"}}]},
        )
        for i in range(1, 6)
    ]

    with patch(
        "app.router_service.httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=responses,
    ) as mock_post:
        for i in range(1, 6):
            res = client.post(
                "/webhook",
                json={
                    "session_id": "sess-limit-6",
                    "channel": "web",
                    "message": f"Pergunta {i}",
                },
            )
            assert res.status_code == 200

    # Na 5ª requisição existem 8 mensagens salvas (turnos 1 a 4); apenas as últimas 6 devem ir no contexto.
    fifth_call_messages = mock_post.await_args_list[4].kwargs["json"]["messages"]
    assert fifth_call_messages == [
        {"role": "system", "content": "Você é um assistente de testes."},
        {"role": "user", "content": "Pergunta 2"},
        {"role": "assistant", "content": "Resp 2"},
        {"role": "user", "content": "Pergunta 3"},
        {"role": "assistant", "content": "Resp 3"},
        {"role": "user", "content": "Pergunta 4"},
        {"role": "assistant", "content": "Resp 4"},
        {"role": "user", "content": "Pergunta 5"},
    ]


@pytest.mark.parametrize(
    "invalid_payload",
    [
        {},
        {"session_id": "sess-1", "channel": "web"},
        {"session_id": "", "channel": "web", "message": "Olá"},
        {"session_id": "sess-1", "channel": "   ", "message": "Olá"},
        {"session_id": "sess-1", "channel": "web", "message": "   "},
        {"session_id": 123, "channel": "web", "message": "Olá"},
    ],
)
def test_webhook_invalid_payload_returns_422(
    client: TestClient,
    invalid_payload: dict[str, Any],
) -> None:
    """Payloads inválidos devem retornar HTTP 422 Unprocessable Entity."""
    response = client.post("/webhook", json=invalid_payload)
    assert response.status_code == 422
