# smart-webhook-router

Microsserviço em **Python 3.11+** construído com **FastAPI**, **Pydantic**, **SQLite (SQLAlchemy)**, **httpx**, **pytest** e **Docker** para roteamento inteligente de mensagens de webhook em 3 camadas.

## Visão Geral

O `smart-webhook-router` recebe mensagens via `POST /webhook`, mantém o histórico de conversa por `session_id` em SQLite (recuperando as últimas 6 mensagens como contexto) e decide a melhor resposta por meio de um pipeline resiliente em 3 camadas:

1. **Camada 1 — Regras Determinísticas (`rule`)**: identifica palavras-chave como `atendente`, `humano` e `suporte` (case-insensitive e sem acento) e responde imediatamente sem chamar a LLM.
2. **Camada 2 — LLM Assíncrona (`llm`)**: envia o contexto da sessão para uma API compatível com OpenAI ou Ollama via `httpx.AsyncClient`, configurável por variáveis de ambiente e protegida por timeout de 5 segundos.
3. **Camada 3 — Fallback Seguro (`fallback`)**: em caso de timeout, erro HTTP ou resposta inválida da LLM, retorna uma resposta segura automaticamente — nunca devolvendo erro `500` ao cliente.

## Arquitetura

```mermaid
flowchart TD
    Client["Cliente / Canal (WhatsApp, Web, Telegram)"] -->|"POST /webhook"| API["FastAPI (app/main.py)"]
    API -->|"Validação Pydantic"| Schema["WebhookRequest"]
    Schema -->|"Consulta últimas 6 msgs"| DB[("SQLite / SQLAlchemy")]
    API -->|"Executa roteamento"| Layer1{"Camada 1: Regra determinística?\n(atendente, humano, suporte)"}
    Layer1 -->|"Sim"| RuleReply["Resposta imediata\nroute_used = rule"]
    Layer1 -->|"Não"| Layer2["Camada 2: httpx AsyncClient\nAPI OpenAI / Ollama (timeout 5s)"]
    Layer2 -->|"Sucesso"| LLMReply["Resposta da LLM\nroute_used = llm"]
    Layer2 -->|"Timeout ou Erro"| Layer3["Camada 3: Fallback Seguro\nroute_used = fallback"]
    RuleReply --> Persist["Salva mensagem do usuário e resposta"]
    LLMReply --> Persist
    Layer3 --> Persist
    Persist --> DB
    Persist -->|"WebhookResponse + latency_ms"| Client
    Monitor["Healthcheck / Monitor"] -->|"GET /health"| Health["SELECT 1 no SQLite"]
    Health --> DB
```

## Estrutura do Projeto

```text
smart-webhook-router/
├── app/
│   ├── __init__.py
│   ├── config.py          # Configurações via variáveis de ambiente
│   ├── database.py        # Engine SQLAlchemy, sessão e healthcheck do SQLite
│   ├── main.py            # Aplicação FastAPI (POST /webhook e GET /health)
│   ├── models.py          # Modelo ORM MessageRecord
│   ├── repository.py      # Leitura das últimas 6 mensagens e persistência
│   ├── router_service.py  # Roteamento em 3 camadas (rule, llm, fallback)
│   └── schemas.py         # Schemas Pydantic de entrada e saída
├── tests/
│   ├── __init__.py
│   └── test_webhook.py    # Suíte pytest com mocks (unittest.mock)
├── .dockerignore
├── .env.example
├── Dockerfile
├── requirements.txt
└── README.md
```

## Variáveis de Ambiente

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./data/webhook_router.db` | URL de conexão do SQLite |
| `LLM_BASE_URL` | `http://localhost:11434/v1` | URL base compatível com OpenAI/Ollama |
| `LLM_MODEL` | `llama3.2` | Modelo utilizado no endpoint `/chat/completions` |
| `LLM_API_KEY` | `""` | Chave Bearer opcional (necessária para OpenAI) |
| `LLM_TIMEOUT_SECONDS` | `5.0` | Timeout máximo da chamada à LLM em segundos |
| `CONTEXT_HISTORY_LIMIT` | `6` | Quantidade de mensagens recentes recuperadas como contexto |

## Execução Local

### 1. Crie o ambiente virtual e instale as dependências

```bash
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Configure as variáveis de ambiente (opcional)

```bash
# Exemplo com Ollama local
export LLM_BASE_URL="http://localhost:11434/v1"
export LLM_MODEL="llama3.2"

# Exemplo com OpenAI
export LLM_BASE_URL="https://api.openai.com/v1"
export LLM_MODEL="gpt-4o-mini"
export LLM_API_KEY="sk-..."
```

### 3. Inicie o servidor

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

A documentação interativa estará disponível em `http://localhost:8000/docs`.

### 4. Execute os testes

```bash
pytest -v
```

## Execução com Docker

### Build da imagem

```bash
docker build -t smart-webhook-router:latest .
```

### Executar o container

```bash
docker run --rm -p 8000:8000 \
  -e LLM_BASE_URL="https://api.openai.com/v1" \
  -e LLM_MODEL="gpt-4o-mini" \
  -e LLM_API_KEY="sua-chave-aqui" \
  -v "$(pwd)/data:/app/data" \
  smart-webhook-router:latest
```

> **Dica para Ollama no host:** ao rodar via Docker no Windows/macOS, utilize `LLM_BASE_URL=http://host.docker.internal:11434/v1`.

## Exemplos de Requisição (`curl`)

### Healthcheck (`GET /health`)

```bash
curl -X GET http://localhost:8000/health
```

Resposta esperada (`200 OK`):

```json
{
  "status": "ok",
  "database": "connected"
}
```

### Rota por Regra Determinística (`route_used: "rule"`)

```bash
curl -X POST http://localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "sessao-001",
    "channel": "whatsapp",
    "message": "Preciso falar com um atendente humano"
  }'
```

Resposta esperada (`200 OK`):

```json
{
  "session_id": "sessao-001",
  "reply": "Entendi que você deseja falar com nossa equipe de atendimento humano. Estou encaminhando sua solicitação para um atendente disponível agora mesmo.",
  "route_used": "rule",
  "latency_ms": 4.12
}
```

### Rota por LLM ou Fallback (`route_used: "llm"` | `"fallback"`)

```bash
curl -X POST http://localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "sessao-002",
    "channel": "web",
    "message": "Quais são os horários de atendimento?"
  }'
```

### Validação de Payload Inválido (`422 Unprocessable Entity`)

```bash
curl -i -X POST http://localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "",
    "channel": "web"
  }'
```
