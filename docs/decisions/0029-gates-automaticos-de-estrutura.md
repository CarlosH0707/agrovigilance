# 0029. Gates automáticos de estrutura

- **Status:** aceita
- **Nota (ADR-0035):** o pyright, deixado para depois aqui, virou o quarto gate (`uv run pyright`). Ver [ADR-0035](0035-pyright-como-quarto-gate.md).
- **Data:** 2026-11-29

## Contexto
A revisão de 2026-11-29 mostrou regras que só existiam escritas: as camadas do [ADR-0017](0017-camadas-dentro-do-pacote.md), "migration aplicada não se edita" ([ADR-0009](0009-migrations-versionadas.md), [ADR-0013](0013-migrations-no-padrao-flyway-com-runner-proprio.md)) e a ordem das migrations. Quem protegia a segunda era só o banco que já tinha aplicado a migration. A regra do projeto é estrutura em vez de prosa: o que importa vira checagem que falha sozinha.

## Decisão
Três gates de comando, rodados antes de dizer que algo está pronto (`uv run ruff check . && uv run lint-imports && uv run pytest`), mais uma recusa de ordem dentro do `migrate`. O manifesto das migrations é checado pelo `pytest`.

- **ruff** (`extend-select = B, UP, BLE, DTZ, PTH, S`, mantendo as regras padrão). Protege contra datetime sem fuso, `except` largo, `open()`/`os.path` no lugar de `pathlib`, SQL montado por string e URL com esquema inesperado. `S101` é liberado nos testes e `S608` na integração. `fetch_forecast` recusa `OPEN_METEO_URL` sem `http(s)://` antes do `# noqa: S310`.
- **import-linter** (`uv run lint-imports`), com três contratos: camadas `entrypoints > application | infrastructure > domain`; o pacote não importa `scripts`; `domain` e `application` sem bibliotecas de IO.
- **Manifesto das migrations**, dentro do `pytest` (`migrations/checksums.sha256`, formato do `sha256sum`) com o teste `scripts/migrations_manifest_test.py`: o conjunto de arquivos e os checksums precisam bater com o disco. Ao criar uma migration, acrescente a linha: `cd migrations && sha256sum V<NNNN>__<nome>.sql >> checksums.sha256`. O checksum é o do conteúdo em bytes, como o `sha256sum` calcula, então o `.gitattributes` marca `migrations/*.sql` e o manifesto como `-text`: o Git não converte fim de linha e o hash não muda entre máquinas.
- **Recusa de ordem no `migrate`** (não é um comando à parte, roda ao migrar): `pending()` levanta `MigrationError` quando uma migration pendente tem versão menor que a última aplicada.

## Consequências
- Cruzar camada, editar migration antiga ou aplicar fora de ordem quebra o gate, e não só a revisão.
- **Limite do manifesto:** a linha da migration nova entra junto na branch, então o teste não distingue "migration nova" de "migration editada com a linha trocada". Alterar uma linha existente do manifesto é sinal vermelho na revisão.
- O manifesto é um passo manual a cada migration (o teste falha e diz o comando).
- O import-linter só vê `import`: `open()` ou `Path.read_text()` em `domain`/`application` passam, e a revisão continua responsável por isso.
- Não checa buraco na numeração nem a imutabilidade do `raw`; CI fica para depois (pyright entrou pelo ADR-0035).

## Alternativas consideradas
- **Comparar com `git show main:migrations/<f>` no teste:** dispensa o manifesto, mas depende de git e de uma `main` local em dia, e na própria `main` vira tautologia.
- **`select = ["ALL"]` no ruff:** traria E501 e regras não discutidas; `extend-select` mantém só o que foi escolhido.
