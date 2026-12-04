# 0035. Pyright como quarto gate de estrutura

- **Status:** aceita (Fase 3.5, item 10)
- **Data:** 2026-12-04
- **Detalha:** [ADR-0029](0029-gates-automaticos-de-estrutura.md)

## Contexto
O ADR-0029 deixou o pyright "para depois". Medido na base: 32 erros no código de produção (29 em `src/`, 3 em `scripts/`), em 6 causas: SQL lido de arquivo é `str` e o psycopg pede `LiteralString`; método de `Protocol` só com docstring; `dict.fromkeys` com `Literal`; `fetchone()` que pode ser `None`; `Field` montado com `timezone: str` e trocado depois; `match` sem `case _`.

## Decisão
- `uv run pyright` é o quarto gate: `[tool.pyright]` no `pyproject.toml`, modo `standard`, `include = ["src", "scripts"]`, testes fora. Dependência `pyright[nodejs]` no grupo `dev` (traz o Node; roda sem Node no PATH).
- Os 32 erros foram corrigidos sem `# type: ignore` e sem desligar regra. O SQL passa por uma função só, `read_query` (`infrastructure/database/sql.py`), dona do `cast` para `LiteralString`: o texto vem de arquivo do repo (ADR-0017), nunca de entrada externa. `migrate.py` faz o mesmo cast onde decodifica o arquivo.
- `Field` nasce com `ZoneInfo` pela fábrica de linha (`kwargs_row`), sem `replace`. Linha única esperada continua falhando alto (`[(x,)] = ...fetchall()`).

## Consequências
- Erro de tipo em produção reprova o gate antes do teste.
- O `LiteralString` é promessa nossa, não prova: o pyright não vê o que roda no banco.
- Testes (132 erros hoje, por fakes e monkeypatch) e o modo `strict` (304 em `src/`) ficam fora; tipos do domínio são o item 11.
- Sem CI nem hook `pre-push` ainda.

## Alternativas consideradas
- `read_bytes()` nos repositórios (bytes é `Query` válida, sem cast) — muda o caminho de execução (depende do `client_encoding`) e espalha a regra em 20 linhas, em vez de um dono.
- Modo `strict` — 304 erros em `src/`, mistura com o item 11.
- Só `src/` — deixaria o `match` sem `case _` do `agv.py` (PY-3 do item 8) de fora.
