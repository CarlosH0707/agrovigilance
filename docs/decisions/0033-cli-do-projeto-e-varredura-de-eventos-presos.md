# 0033. CLI do projeto (`scripts/agv.py`) e varredura de eventos presos

- **Status:** aceita. Comandos entregues: `raw republish`, `worker drain`, `webhook send`, `snapshot show [--assess]` e `dlq peek` (Fase 3.5, item 8). `webhook send` (HTTP para a API, para passar pela mesma validação) e `dlq peek` (boto3, como o `redrive_dlq.py`) não chamam caso de uso do pacote: são ferramentas sobre a API e sobre o SQS, sem regra de negócio.
- **Nota (ADR-0034):** a republicação do clima passou a mandar mensagens `event_ids` agrupadas por talhão, em lotes de até 1000; `field_events` continua uma mensagem por evento. A contagem impressa segue por evento. Ver [ADR-0034](0034-coleta-da-open-meteo-como-unidade-de-trabalho.md).
- **Data:** 2026-12-04
- **Detalha:** [ADR-0004](0004-publicar-apos-commit-sem-outbox.md)

## Contexto
O ADR-0004 aceitou a perda de publicação entre o commit e o publish, com a "varredura por `status` pendente" como mitigação, mas ninguém a escreveu. Evento com a fila fora fica `received` para sempre e o reenvio do cliente leva `200 duplicate` (revisão de 2026-11-29).

## Decisão
- `scripts/agv.py` é o CLI do projeto: argparse (stdlib), subcomandos `<grupo> <ação>`, `main(argv) -> int`. Comandos são finos: montam conexão e fila, chamam um caso de uso do pacote e imprimem.
- Primeiro comando: `uv run --env-file .env python scripts/agv.py raw republish [--older-than MIN] [--dry-run]`. Lê `received` mais velho que `MIN` minutos (inteiro de 1 a 5256000, ou seja, até 10 anos; padrão 15) nas duas tabelas do raw e publica a mensagem fina de cada um. `--dry-run` só lista. A saída conta por fonte (`field_events: N`, `open_meteo_events: M`).
- Não escreve no raw: o status só muda pelo worker, que é idempotente (ADR-0021/0022/0028). Republicar o que já está na fila ou na DLQ é duplicata inofensiva.
- Procedimento de recuperação: corrigir a causa, `scripts/redrive_dlq.py`, `raw republish --dry-run`, `raw republish`.
- Se a fila cair no meio, o comando sai com erro, sem contagem parcial; rodar de novo é seguro (o worker é idempotente).
- Varredura manual, como o redrive (ADR-0023). Os demais scripts continuam separados.

## Consequências
- Fecha o risco do ADR-0004 sem migration, status novo nem outbox.
- Sem índice, a varredura faz seq scan no raw; aceitável para comando manual.
- `received` não distingue "nunca publicado" de "na fila": com o worker parado por horas, o comando republica o que já está na fila.
- A mensagem fina passa a ter três cópias (ingestão de apontamento, de clima e republicação); o CA8 (`tests/contracts/republish_contract_test.py`) pega divergência contra o worker.

## Alternativas consideradas
- Status `published` gravado após o publish: migration, uma escrita a mais por evento (168 por coleta) e corrida com o worker na mesma coluna.
- A API republicar no reenvio duplicado: muda o contrato do ADR-0016 e não cobre o poller.
