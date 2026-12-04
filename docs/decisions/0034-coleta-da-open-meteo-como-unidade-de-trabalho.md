# 0034. Coleta da Open-Meteo como unidade de trabalho na fila

- **Status:** aceita
- **Data:** 2026-12-04
- **Revisa:** [ADR-0018](0018-ingestao-open-meteo-por-hora.md) (mensagem por hora), [ADR-0022](0022-field-snapshot-recalculado-por-talhao.md) (refresh por mensagem de hora), [ADR-0028](0028-anti-spam-de-alertas.md) (168 avaliações por coleta) e [ADR-0033](0033-cli-do-projeto-e-varredura-de-eventos-presos.md) (formato da republicação)

## Contexto
A prova do item 9 da Fase 3.5 mostrou que o worker grava alerta falso. Cada uma das 168 mensagens de uma coleta recalculava o snapshot e avaliava o alerta, e no meio da coleta o snapshot misturava horas novas e antigas. A janela de pulverização dava `no_window` falso, e o anti-spam o prendia por 4 h.

## Decisão
- O poller publica **uma mensagem por talhão e coleta**: `{"source": "open_meteo_events", "event_ids": [...], "tenant_id", "field_id"}`, na ordem da coleta, só depois de todas as linhas do raw commitadas (ADR-0004). Coleta sem hora nova não publica.
- O worker valida a mensagem como união discriminada por `source`, carrega e converte **todas** as horas e grava no core numa transação (`insert_all`). Só depois recalcula o snapshot e avalia o alerta, uma vez por (tenant, talhão), e marca o raw `processed`.
- Tudo ou nada: id ausente ou hora inválida não grava nada, o raw continua `received` e a mensagem volta à fila (DLQ no 3º recebimento). Reentrega não duplica o core, deixa o snapshot igual e não grava alerta novo.
- `agv raw republish` agrupa o clima por (tenant, talhão), na ordem de `ingested_at`, em mensagens de até 1000 ids. `field_events` não muda: uma mensagem com `event_id` por evento.
- Raw, chave de idempotência, fila, DLQ e a regra do alerta (`alert_policy`, `spraying_window`) não mudam.

## Consequências
- Uma mensagem (~7 KB, bem abaixo do limite de 256 KiB da SQS) no lugar de 168; uma avaliação por coleta.
- Uma hora ruim segura a coleta inteira. É aceitável: o ADR-0031 já valida a resposta na coleta.
- **Mensagem antiga** (`event_id` de clima, sem `event_ids`) é inválida e vai para a DLQ. Recuperação: `agv raw republish` manda os eventos `received` no formato novo; em dev, drenar a fila antes do deploy. Não faça redrive dessas mensagens da DLQ: elas falham de novo e voltam para lá.
- **Limite conhecido:** se o poller cair no meio da coleta e rodar de novo na mesma hora UTC, a 2ª execução publica só as horas que faltavam, e o worker avalia sobre uma coleta partida (horas antigas e novas). É raro; as horas presas voltam por `raw republish`.
- O lote de 1000 na republicação pode partir uma coleta só quando há mais de 5 coletas presas do mesmo talhão.
- Mais de um worker em paralelo continua fora de escopo (limite do ADR-0022).

## Alternativas consideradas
- Manter uma mensagem por hora e avaliar só quando não sobra evento `received` do talhão no raw — um evento preso cala os alertas do talhão até alguém rodar `raw republish`, ainda corre contra o poller, e o apontamento no meio da coleta vê o core misturado.
- Snapshot só da última coleta completa — exigiria o tamanho da coleta no core (migration) e manteria os 168 recálculos.
