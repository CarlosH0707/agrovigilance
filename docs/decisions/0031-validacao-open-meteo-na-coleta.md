# 0031. Validação da Open-Meteo na coleta com a regra do worker

- **Status:** aceita
- **Data:** 2026-12-03
- **Complementa:** [ADR-0018](0018-ingestao-open-meteo-por-hora.md) e [ADR-0019](0019-canonical-payload-por-tipo.md)

## Contexto
A coleta (`client.parse_forecast`) aceitava `utc_offset_seconds` ausente e não olhava unidade, variável nem valor; o worker (`weather_forecast.from_raw`) reprovava. Uma resposta fora do formato virava 168 linhas no raw e 168 mensagens por talhão na DLQ a cada coleta. Eram duas regras que podiam divergir.

## Decisão
- `domain/weather_forecast.validate(payload)` é a regra única do formato: offset igual a 0, unidades de `EXPECTED_UNITS`, as quatro variáveis presentes na hora, valores numéricos e finitos (sem `bool`, NaN ou infinito) ou `null`, e `time` ISO sem fuso. Levanta `ValueError`.
- `from_raw` chama `validate` antes de montar; `parse_forecast` chama `validate` em cada hora recortada e só devolve a lista se todas passarem; resposta sem nenhuma hora também é recusada. Resposta inválida é recusada inteira: nada vai ao raw nem à fila, e `collect` registra a falha do talhão (o poller sai com 1).
- O worker continua mandando dado inválido para a DLQ (bug na ingestão, ADR-0019/0021). Um teste de contrato em `tests/contracts/` ([ADR-0030](0030-testes-de-contrato.md)) prova que, para cada variante inválida, coleta e worker reprovam juntos. Um teste garante `set(HOURLY) == set(EXPECTED_UNITS)`.

## Consequências
- Mudança real de formato da Open-Meteo faz a coleta falhar alto em vez de encher a DLQ; ainda sem alerta de operação (só stderr).
- `time` com fuso explícito, antes sobrescrito para UTC em silêncio, passa a ser reprovado.
- Raw antigo não é limpo.

## Alternativas consideradas
- Modelo Pydantic da resposta inteira em `infrastructure/open_meteo/` — voltaria a ter duas regras (coleta e worker) que podem divergir.
