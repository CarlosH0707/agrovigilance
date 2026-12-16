# AgroVigilance

Motor assíncrono 24/7 que cruza **clima**, **cotações de commodities** e **apontamentos de manejo no campo** para mandar alertas úteis ao produtor, de preferência pelo WhatsApp.

> Projeto pessoal e laboratório de System Design: ingestão idempotente, arquitetura orientada a eventos, CQRS e um agente de IA com guardrails determinísticos.

## Por que existe

Quem toca uma lavoura olha dez telas diferentes para decidir se dá para pulverizar hoje ou se o talhão aguenta máquina. O AgroVigilance junta essas fontes, avisa só quando há risco real e não repete o mesmo alerta toda hora.

## Casos de uso do MVP

1. **Janela de pulverização:** previsão horária (temperatura, umidade, chance de chuva, vento) × pulverização agendada. Alerta se as condições saírem da faixa.
2. **Risco de colheita ou tráfego no talhão:** chuva acumulada ou umidade alta.
3. **Cotações** (soja/milho): entram depois do núcleo estar estável.

## Estado atual

✅ **Fases 0 a 3.5 concluídas**: documentação, setup (Python + Postgres 19 + Floci), migrations, fila + DLQ, webhook e poller da Open-Meteo idempotentes, worker que leva os eventos para `core` e `read.field_snapshot`, DLQ com redrive, regras da janela de pulverização com anti-spam e o notifier que envia os alertas pelo `ConsoleChannel`. Próxima: **Fase 4** (WhatsApp e cotações). Veja o [ROADMAP](ROADMAP.md).

## Documentação

| Arquivo | Conteúdo |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Componentes, fluxo de dados, modelo de dados, domínio |
| [ROADMAP.md](ROADMAP.md) | Fases, entregas e critérios de pronto |
| [AGENTS.md](AGENTS.md) | Regras para agentes de IA (e humanos) que trabalham no repo |
| [docs/decisions/](docs/decisions/) | Registro de decisões de arquitetura (ADRs) |

## Stack prevista

Python 3.14 · `uv` · `pytest` · testcontainers · psycopg 3 · FastAPI · PostgreSQL 19 · SQS (Floci em dev) · Docker Compose. Detalhes em [ADR-0006](docs/decisions/0006-stack-e-ambiente-local.md) e [ADR-0011](docs/decisions/0011-python-uv-e-testes.md).

## Como rodar

Pré-requisitos: Docker Engine com Compose e [`uv`](https://docs.astral.sh/uv/).

```bash
cp .env.example .env        # ajuste se quiser; o .env fica fora do git
docker compose up -d --wait # Postgres 19 (porta 5432) e Floci/SQS (porta 4566)
uv run --env-file .env python scripts/migrate.py  # aplica as migrations pendentes
uv run --env-file .env python scripts/create_queues.py  # cria fila + DLQ (o Floci não guarda: rode após cada up)
uv run --env-file .env python scripts/redrive_dlq.py  # devolve a DLQ para a fila, depois de corrigir a causa
uv run --env-file .env python scripts/agv.py raw republish [--older-than MIN] [--dry-run]  # republica eventos presos em received (ADR-0033)
uv run --env-file .env python scripts/agv.py worker drain  # processa o que está na fila e sai ("processadas N")
uv run --env-file .env python scripts/agv.py webhook send --tenant T --field F --scheduled-for ISO [--product P] [--product-class C] [--equipment E] [--source-event-id S] [--type pulverizacao_concluida] [--url URL]  # POST /webhooks/field
uv run --env-file .env python scripts/agv.py snapshot show --tenant T --field F [--assess]  # agendamento e previsão do talhão; --assess avalia sem gravar alerta
uv run --env-file .env python scripts/agv.py dlq peek  # conta e mostra até 10 mensagens da DLQ sem mexer
uv run --env-file .env uvicorn agrovigilance.entrypoints.api:app  # API em http://localhost:8000 (/docs)
uv run --env-file .env python -m agrovigilance.entrypoints.poller    # coleta a previsão de cada talhão cadastrado
uv run --env-file .env python -m agrovigilance.entrypoints.worker    # loop: fila → core → snapshot → alerta
uv run --env-file .env python -m agrovigilance.entrypoints.notifier  # loop: envia os alertas pendentes (ADR-0037)
uv run --env-file .env python scripts/agv.py alerts send  # uma passada do notifier e sai (enviados, segurados, pulados)
uv run --env-file .env python scripts/agv.py alerts cost --since 2026-12-01  # entregas de WhatsApp e custo estimado
uv run pytest                  # testes unitários (não precisam do Docker)
uv run pytest -m integration   # testes de integração (sobem Postgres e Floci descartáveis via testcontainers)
```

Testes unitários ficam ao lado do módulo que testam (`foo.py` → `foo_test.py`); `tests/` guarda só config compartilhada e o smoke test ([ADR-0012](docs/decisions/0012-testes-ao-lado-do-codigo.md)).

Para parar: `docker compose down` (os dados do Postgres ficam no volume `pgdata`; `down -v` apaga).

## WhatsApp (ADR-0038)

O notifier envia por `ConsoleChannel` (padrão) ou pela Cloud API da Meta com `ALERT_CHANNEL=whatsapp`. Variáveis (veja `.env.example`): `ALERT_CHANNEL`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_API_URL` (padrão `https://graph.facebook.com/v23.0`; só `https://`, ou `http://` para `127.0.0.1`/`localhost`), `WHATSAPP_TEMPLATE` (padrão `alerta_pulverizacao`), `WHATSAPP_TEMPLATE_LANG` (padrão `pt_BR`) e `WHATSAPP_PRICE_BRL` (padrão `0.035`, só para `agv alerts cost`). Sem token ou phone number id com `whatsapp`, o processo não sobe.

Setup na Meta (manual, fora do código): crie o app e a conta WhatsApp Business, registre o número, gere o token e aprove o template `utility` `alerta_pulverizacao` (pt_BR): "Alerta de pulverização no talhão {{1}}, agendada para {{2}}. {{3}} Detalhes: {{4}}. Mensagem automática do AgroVigilance."
