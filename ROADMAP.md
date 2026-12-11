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

## Fase 3 — Harness e alertas ✅ feita

**Pronto quando:** a regra de janela de pulverização gera um alerta no console, sem repetir o mesmo alerta dentro da janela de anti-spam.

- [x] Regras determinísticas da janela de pulverização (ADR-0024) e previsão de 7 dias (ADR-0025)
- [x] Cadastro de produtores, contatos, propriedades e talhões; poller lê os talhões do banco (ADR-0026)
- [x] Produto e equipamento no agendamento, com catálogo de produtos; talhão não cadastrado é recusado (ADR-0027)
- [x] Anti-spam de alertas: primeiro na véspera, depois só se o nível mudar, intervalo mínimo de 4 h salvo piora (ADR-0028)
- [x] `ConsoleChannel` e notifier com `LISTEN/NOTIFY` + varredura, silêncio 21h–6h (ADR-0037)
- [x] Texto do alerta por template, sem LLM (ADR-0020)

## Fase 3.5 — Endurecimento ✅ feita (antes do `ConsoleChannel`)

Vem da revisão do estado atual de 2026-11-29 (5 revisores automáticos, mutação com mutmut: 91% dos mutantes mortos). Nenhum dado corrompido hoje, mas há testes que não pegam bug real na lógica arriscada e três bugs latentes (itens 5, 6 e 7). A regra é **estrutura em vez de prosa**: cada regra que hoje só está escrita vira lint, tipo ou teste que falha sozinho.

> Exceção às regras do topo: a 3.5 começa com a Fase 3 incompleta (decisão de 2026-11-29: endurecer antes de construir o envio de alertas). O item 9, se a mudança vier, não cabe numa quarta só.

**Pronto quando:** `ruff check`, `lint-imports`, `pyright src` e o teste do manifesto de migrations passam; os testes dos itens 2 e 3 existem e falham se o comportamento que cobrem for quebrado; os itens 5, 6 e 7 estão corrigidos; e o item 9 provou que não há alerta falso ou o recálculo foi corrigido com ADR.

1. [x] Gates de estrutura *(ADR)*: `ruff`, `import-linter` e `pydantic` declarados no `pyproject`, regras extras do ruff, contrato de camadas (ADR-0017), manifesto de checksums das migrations com teste (hoje só o banco que já aplicou protege) e recusa de migration com versão menor que a última aplicada
2. [x] Testes da janela de pulverização e do fuso: fuso exótico no conftest, `now` com segundos, campos do resultado, equipamento e produto no contexto, borda da tolerância do produtor, chave do webhook fixa
3. [x] Testes de contrato na integração: `fetched_at` vem da coleta, anti-spam compara com o último alerta, dois workers com o lock, reentrega no core do clima, resposta da Open-Meteo aceita pelo worker
4. [x] Índices por talhão no `core` e remoção dos índices sem uso no `raw` (migration nova)
5. [x] Validar a resposta da Open-Meteo na coleta: o poller não grava o que o worker rejeita *(ADR; revisa ADR-0018/0019)*
6. [x] Tenant na chave de idempotência do webhook *(ADR; revisa o ADR-0002 e a frase do ADR-0018 sobre o hash do webhook)*
7. [x] Republicar evento preso em `received` (a varredura que o ADR-0004 prometeu) via o primeiro comando do CLI do projeto `scripts/agv.py` *(ADR do CLI)*
8. [x] CLI do projeto, demais comandos (worker uma vez, enviar webhook, ver snapshot, espiar a DLQ) e feature map do QA
9. [x] Provar se o recálculo do snapshot e do anti-spam a cada hora da coleta gera alerta falso; se gerar, ADR para recalcular uma vez por talhão e coleta *(prova: 1 sessão; mudança, se vier: 2 sessões)*
   - [x] Prova: **gera**. No meio da coleta o snapshot mistura horas da coleta nova e da anterior (ou só tem parte das horas, na primeira coleta), a busca de janela falha e grava `no_window`, que é piora e passa na hora; a volta para `postpone` fica presa pelo intervalo de 4 h. Repro em `tests/contracts/poller_alert_contract_test.py` (`xfail` estrito)
   - [x] ADR e correção ([ADR-0034](docs/decisions/0034-coleta-da-open-meteo-como-unidade-de-trabalho.md)): a coleta vira uma mensagem por talhão; o worker grava a coleta inteira no core numa transação e avalia o alerta uma vez. Os `xfail` saíram
10. [x] Verificador de tipos (pyright) em `src` e `scripts` ([ADR-0035](docs/decisions/0035-pyright-como-quarto-gate.md)): 32 erros zerados, modo `standard`, testes fora
11. [x] Tipos do domínio: enums nos ajustes do perfil, status do raw com CHECK (V0012), tipo único da mensagem da fila; `tenant_id` só como UUID canônico na entrada ([ADR-0036](docs/decisions/0036-tenant-id-canonico-na-entrada.md))
12. [x] Limpeza: `last_operation_type`/`last_operation_at` saíram do snapshot (V0013) e `brand` do contexto (nota de status nos ADR-0022 e ADR-0024); os dois SELECTs de talhão ficaram como estavam, agora com teste de integração; saíram `Fields.exists` (o worker usa `get`), a checagem repetida de cultura sem perfil (`UnknownCrop`, num lugar só) e dois testes redundantes de `products_test.py`; `ARCHITECTURE.md` em dia; de jardinagem também entraram o CHECK do fuso IANA da propriedade (V0014), um helper de migrations nos testes de integração, um teste contra drift do `ARCHITECTURE.md`, um aviso no log para cultura sem perfil e a receita do QA sem `last_operation_*`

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
