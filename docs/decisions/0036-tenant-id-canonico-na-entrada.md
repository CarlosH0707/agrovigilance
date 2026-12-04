# 0036. `tenant_id` canônico na entrada do webhook

- **Status:** aceita
- **Data:** 2026-12-04

## Contexto
O `POST /webhooks/field` aceitava qualquer texto em `tenant_id`. Na `main`, o `exists.sql` converte o tenant para `uuid` sem ligar para caixa: um tenant em maiúsculas passava no worker, mas o raw, o core e o snapshot guardam o texto como veio. O mesmo produtor virava dois tenants (`ABC...` e `abc...`), o agendamento ficava sem previsão e o alerta nunca saía. A chave de idempotência também usa o texto do tenant ([ADR-0032](0032-chave-de-idempotencia-do-webhook-por-produtor.md)).

## Decisão
`FieldEvent.tenant_id` continua `str`, mas só é aceito se for o UUID canônico (minúsculo, com hífens: `str(UUID(v)) == v`). Qualquer outra grafia (maiúsculas, `{...}`, sem hífen, `urn:uuid:`, texto livre) devolve **422**, sem gravar no raw nem publicar.

## Consequências
- A chave de idempotência de um evento canônico não muda.
- Quem enviava `tenant_id` fora do formato passa a levar 422 (hoje só os testes faziam isso).
- Linhas antigas com tenant não canônico continuam no raw, mas o reenvio pelo webhook é recusado.

## Alternativas consideradas
- Normalizar (`str(UUID(v))`) e seguir: esconde o erro do cliente, e o raw deixa de guardar o corpo como chegou (o payload e a chave divergiriam do que o cliente mandou).
- Corrigir só o `exists.sql`: o tenant em maiúsculas continuaria gravado em core e snapshot com outra grafia.
