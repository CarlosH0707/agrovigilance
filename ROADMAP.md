# Roadmap

Ritmo: **45–60 min por semana** (quartas). Cada item cabe em uma sessão. Uma fase só começa quando a anterior cumpre o critério de pronto.

## Fase 0 — Documentação ✅ concluída

- [x] README, AGENTS, ARCHITECTURE, ROADMAP
- [x] ADRs iniciais (0001–0011)
- [x] Confirmar a versão do PostgreSQL (19) e o suporte do Floci a DLQ/redrive (ADR-0006)
- [x] Padrão de migrations (ADR-0009)
- [x] Schemas do banco e nomes das tabelas raw (ADR-0010)
- [x] Python 3.14, `uv` e `pytest` (ADR-0011)

## Fase 1 — Setup e ingestão idempotente ✅ concluída

**Pronto quando:** o mesmo evento enviado duas vezes gera uma linha na tabela raw e uma mensagem na fila, e a lógica tem testes unitários passando (e de integração onde só o banco garante, ADR-0014).

- [x] Esqueleto Python 3.14 com `uv`, `pytest` e `src/agrovigilance/`
- [x] Instalar Docker Engine e `uv` no WSL
- [x] Docker Compose com Postgres 19 + Floci subindo e respondendo
- [x] Migrations: schemas `raw`/`core`/`read`, `raw.open_meteo_events`, `raw.field_events` (runner próprio, ADR-0013)
- [x] Testes de integração com testcontainers (ADR-0014)
- [x] Filas `agrovigilance-events` e `agrovigilance-events-dlq` (`maxReceiveCount=3`), com teste de integração contra o Floci (ADR-0015)
- [x] `POST /webhooks/field` com idempotência, publicação na fila e teste de integração (ADR-0016, ADR-0017)
- [x] Ingestão Open-Meteo para um talhão fixo (ADR-0018)
- [x] Testes unitários das chaves de idempotência e do fluxo de ingestão (com fakes)
- [x] Conferência manual do envio duplicado (webhook e Open-Meteo)

## Fase 2 — Processamento e read model ✅ concluída

**Pronto quando:** um worker consome a fila e `field_snapshot` reflete o último estado do talhão; mensagem que falha 3x cai na DLQ.

- [x] Canonical payload (formato interno único por tipo de evento): tabelas por tipo em `core` (ADR-0019)
- [x] Worker consumidor idempotente, em loop com long polling (ADR-0021)
- [x] `field_snapshot` por talhão, recalculado a partir de `core` (ADR-0022)
- [x] Teste de DLQ e redrive, com redrive nativo por script (ADR-0023)

## Fase 3 — Harness e alertas

**Pronto quando:** a regra de janela de pulverização gera um alerta no console, sem repetir o mesmo alerta dentro da janela de anti-spam.

- [x] Regras determinísticas da janela de pulverização (ADR-0024) e previsão de 7 dias (ADR-0025)
- [x] Cadastro de produtores, contatos, propriedades e talhões; poller lê os talhões do banco (ADR-0026)
- [x] Produto e equipamento no agendamento, com catálogo de produtos; talhão não cadastrado é recusado (ADR-0027)
- [x] Anti-spam de alertas: primeiro na véspera, depois só se o nível mudar, intervalo mínimo de 4 h salvo piora (ADR-0028)
- [ ] `ConsoleChannel`
- [ ] Texto do alerta por template, sem LLM (ADR-0020)

## Fase 4 — WhatsApp e cotações

- [ ] `WhatsAppChannel` (Cloud API oficial, medir custo dos alertas proativos)
- [ ] Agente LLM que interpreta o apontamento em texto livre (saída Pydantic, pergunta o que faltar), com evals de mensagens reais (ADR-0020)
- [ ] Responder perguntas do produtor com uma consulta ao snapshot (ADR-0020)
- [ ] Cotações de soja/milho
- [ ] Risco de colheita/tráfego no talhão

## Depois (sem data)

- Outbox transacional
- Deploy em nuvem com custo mensal medido
- Mais de um produtor
