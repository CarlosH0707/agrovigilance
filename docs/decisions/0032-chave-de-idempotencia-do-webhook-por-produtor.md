# 0032. Chave de idempotência do webhook por produtor

- **Status:** aceita
- **Data:** 2026-12-03
- **Revisa:** [ADR-0002](0002-idempotencia-na-ingestao.md) e [ADR-0016](0016-fastapi-para-a-api-http.md)

## Contexto
`raw.field_events` tinha `UNIQUE (idempotency_key)` no banco inteiro, e a chave `field_event:{source_event_id}` não leva o tenant. Dois produtores com o mesmo `source_event_id` colidiam: o segundo recebia `200 duplicate` e o evento sumia. O hash (sem `source_event_id`) já leva o tenant.

## Decisão
- A unicidade passa a ser `UNIQUE (tenant_id, idempotency_key)` (V0011), e o insert usa `ON CONFLICT (tenant_id, idempotency_key) DO NOTHING`. A unicidade fica no banco, que é o dono do estado, no escopo do produtor.
- A string da chave (`field_event:{source_event_id}`) não muda: o domínio e os eventos já gravados ficam intactos, e o reenvio de um evento antigo (mesmo tenant, mesmo id) continua sendo duplicata.
- Fora de escopo: autenticação do webhook (o `tenant_id` continua vindo do corpo) e `raw.open_meteo_events` (a chave dele já leva o tenant; segue com UNIQUE global).

## Consequências
- Um produtor não apaga mais o evento de outro; ainda pode criar evento em nome de outro até haver login.
- Duas convenções de unicidade no raw (por tenant no webhook, global na Open-Meteo, com o tenant na string).
- `ADD CONSTRAINT UNIQUE` cria índice com lock na tabela; aceitável no volume atual.
- Ordem de deploy: migrar antes de subir a API nova, e não rodar a API velha num banco em V0011. Com o `ON CONFLICT` apontando para uma constraint que não existe, todo webhook leva 500 (nada é gravado, e o reenvio funciona depois).

## Alternativas consideradas
- Tenant dentro da string (`field_event:{tenant}:{source_event_id}`) — eventos antigos mudariam de chave; a compatibilidade exigiria reescrever o raw (quebra "raw só INSERT") ou procurar a chave antiga no código para sempre.
