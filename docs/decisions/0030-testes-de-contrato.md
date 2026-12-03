# 0030. Testes de contrato em `tests/contracts/`

- **Status:** aceita
- **Data:** 2026-12-03
- **Amplia:** [ADR-0012](0012-testes-ao-lado-do-codigo.md) e [ADR-0014](0014-testes-de-integracao-com-testcontainers.md)

## Contexto
Teste de contrato é o que protege um acordo entre duas peças que nenhum lado testa sozinho (poller e worker, política de alerta e repositório, fila e core). Ele não tem módulo dono, então o ADR-0012 (teste ao lado do módulo) não diz onde fica, e o ADR-0014 reserva `tests/integration/` ao que só o banco garante. A revisão de 2026-11-29 achou cinco contratos sem teste, com mutantes que sobreviviam.

## Decisão
- Testes de contrato ficam em `tests/contracts/`, um arquivo por contrato: `<peça_a>_<peça_b>_contract_test.py`.
- Usam o código real dos dois lados; nunca um payload feito à mão no lugar do produtor. A docstring de cada teste diz o contrato e o ADR que ele protege.
- A pasta diz o que o teste protege; o marcador diz como roda: sem Docker, roda no `uv run pytest`; com Postgres ou Floci, leva `@pytest.mark.integration` e roda só com `-m integration`. Não há marcador `contract`.
- As fixtures de container (`pg_server`, `db`, `floci_url`, `sqs`, `tenant`, `conn`) moram em `tests/fixtures/containers.py` e o `conftest.py` da raiz as carrega via `pytest_plugins`, para servirem a `tests/integration/` e a `tests/contracts/`.

## Consequências
- Todo contrato entre peças tem lugar óbvio e um teste que reprova o mutante conhecido.
- `tests/` passa a ter três coisas: fixtures, integração e contratos.
- Um contrato e um teste de integração podem se parecer; a regra é que o contrato cruza duas peças reais.

## Alternativas consideradas
- Marcador `contract` como terceiro modo de execução: mistura teste rápido com teste que precisa de container e pede um terceiro comando sem rodar nada a mais.
- Contratos ao lado de um dos módulos: escolhe um lado arbitrariamente e esconde o outro.
