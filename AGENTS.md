# AGENTS.md

Instruções para agentes de IA (Claude Code, Codex, etc.) e para quem mais contribuir. Leia antes de mexer em qualquer coisa.

## Contexto

- Projeto pessoal, tocado em **entregas pequenas de 45–60 min por semana**. Prefira mudanças pequenas e completas a grandes e pela metade.
- O objetivo é aprender e demonstrar System Design. Cada escolha não óbvia precisa de uma justificativa registrada.
- Visão geral em [README.md](README.md), desenho em [ARCHITECTURE.md](ARCHITECTURE.md), o que vem a seguir em [ROADMAP.md](ROADMAP.md).

## Regras de trabalho

1. **Faça o mínimo que resolve a tarefa.** Nada de abstração "para o futuro", dependência nova sem motivo ou camada extra. Biblioteca padrão e recursos nativos primeiro.
2. **Não corte segurança, validação nem testes** da lógica arriscada (idempotência, deduplicação, anti-spam, parsing de payload externo).
3. **Siga o roadmap.** Não adiante fases. Se a tarefa exigir algo de uma fase futura, pergunte.
4. **Nunca commite direto na `main`** (a partir da Fase 1). Cada task tem sua branch `feature/<descricao>` ou `release/<marco>`, criada a partir da `main` atualizada. No fim da task: `git merge --no-ff` na `main` e a branch é apagada. Detalhes em [ADR-0008](docs/decisions/0008-fluxo-de-branches.md).
5. **Commits pequenos**, mensagem em português no imperativo (`adiciona tabela raw.field_events`). Não faça commit, merge nem push sem o dono pedir.
6. **Mudança no banco só por migration** em `migrations/V<NNNN>__<nome>.sql` (padrão do Flyway, 4 dígitos, snake_case), aplicada com `uv run --env-file .env python scripts/migrate.py`. Migration aplicada não se edita: crie outra, e acrescente a linha dela ao manifesto: `cd migrations && sha256sum V<NNNN>__<nome>.sql >> checksums.sha256`. Ver [ADR-0009](docs/decisions/0009-migrations-versionadas.md) e [ADR-0013](docs/decisions/0013-migrations-no-padrao-flyway-com-runner-proprio.md) e [ADR-0029](docs/decisions/0029-gates-automaticos-de-estrutura.md).
7. **Sem segredos no repo.** Configuração via variáveis de ambiente; `.env` fica fora do git.

## Decisões de projeto

Toda decisão de arquitetura, stack ou trade-off vira um **ADR** em [`docs/decisions/`](docs/decisions/), seguindo o template de lá ([ADR-0001](docs/decisions/0001-registrar-decisoes-como-adr.md)).

- Antes de propor algo que contradiz um ADR aceito, aponte o conflito e proponha um ADR novo que o substitua. Não edite o antigo silenciosamente.
- **Espelho no second brain:** cada ADR novo ou alterado também é registrado na nota do projeto no Obsidian (`01-Projetos/AgroVigilance.md`, seção de decisões) com uma linha de resumo e o número do ADR. O repo é a fonte da verdade do texto completo.
- Atualize `ARCHITECTURE.md` e `ROADMAP.md` quando uma decisão mudar o que está descrito neles.

## Convenções de código (a partir da Fase 1)

- Python 3.14, pacote em `src/agrovigilance/`, dependências com `uv` ([ADR-0011](docs/decisions/0011-python-uv-e-testes.md)).
- **Camadas** ([ADR-0017](docs/decisions/0017-camadas-dentro-do-pacote.md)): `domain/` (regras puras, sem IO), `application/` (casos de uso + portas `Protocol`), `infrastructure/` (`database/<schema>/<tabela>/` com `repository.py` e `queries/` com um `.sql` por query; `queues/<fila>/publisher.py`; clientes de APIs externas em `<api>/client.py`), `entrypoints/` (API, poller, depois worker). `domain` não importa outras camadas; o pacote nunca importa de `scripts/`.
- Nomes de código em inglês; documentação e commits em português.
- **Toda lógica nova chega com teste unitário** (`pytest`), sem banco nem fila: use fakes atrás de interfaces simples. Antes de dizer que algo está pronto, rode os gates ([ADR-0029](docs/decisions/0029-gates-automaticos-de-estrutura.md)): `uv run ruff check . && uv run lint-imports && uv run pyright && uv run pytest`.
- **O que só o banco garante** (constraints, `ON CONFLICT`, migrations) ganha teste de integração em `tests/integration/` com testcontainers, rodado com `uv run pytest -m integration` ([ADR-0014](docs/decisions/0014-testes-de-integracao-com-testcontainers.md)).
- **Teste unitário fica ao lado do módulo**: `foo.py` → `foo_test.py` na mesma pasta. `tests/` é só para config/fixtures compartilhadas, o smoke test, o teste do `ARCHITECTURE.md` contra drift, `tests/integration/` e `tests/contracts/` (acordo entre duas peças, código real dos dois lados: [ADR-0030](docs/decisions/0030-testes-de-contrato.md); [ADR-0012](docs/decisions/0012-testes-ao-lado-do-codigo.md)).
- **Fuso da suíte:** o `conftest.py` da raiz fixa `TZ=Pacific/Kiritimati` (UTC+14) para todos os testes, para que código que use o fuso local da máquina quebre em qualquer ambiente. Teste que precise de outro fuso passa-o explicitamente (`ZoneInfo`).
- Banco organizado nos schemas `raw`, `core` e `read` ([ADR-0010](docs/decisions/0010-schemas-do-banco.md)).
- Tipagem nos limites (payloads externos, mensagens de fila, saída do LLM) com Pydantic.

## Glossário rápido

- **Talhão (field):** área da fazenda manejada como unidade. `field_id` no código.
- **Apontamento de campo:** registro de uma operação (pulverização agendada/concluída, colheita, etc.).
- **Janela de pulverização:** período em que vento, chuva e umidade permitem aplicar defensivo com eficácia.
- **Tenant:** o produtor ou fazenda dona dos dados.
