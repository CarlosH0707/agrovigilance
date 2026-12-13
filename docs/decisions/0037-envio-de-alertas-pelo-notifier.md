# 0037. Envio de alertas pelo notifier (`LISTEN/NOTIFY` + varredura)

- **Status:** aceita (as consequências de reentrega por contato foram reduzidas pelo [ADR-0038](0038-whatsapp-channel-e-entrega-por-contato.md))
- **Data:** 2026-12-10

## Contexto
O worker grava o alerta em `core.alerts` e não envia (ADR-0028: falha do canal somada ao anti-spam deixaria alertas que nunca saem). Falta o processo que entrega ao produtor, com texto por template (ADR-0020) e canal de console (ADR-0005), e que não acorde o pai de madrugada.

## Decisão
- **Processo novo, o notifier** (`entrypoints/notifier.py`). Uma conexão autocommit dedicada faz `LISTEN core_alerts`, uma passada e depois espera aviso por até `SWEEP_SECONDS` (300): aviso ou tempo vencido dispara `send_pending`. O payload do aviso é ignorado.
- **O worker avisa só no commit:** `pg_notify('core_alerts', id)` na mesma transação do `record_if`. Gravou, um aviso; recusa do anti-spam ou rollback, nenhum.
- **O `NOTIFY` é só atalho:** a entrega depende da tabela e da varredura (aviso perdido, falha de envio, silêncio). Sem `LISTEN` o alerta só atrasa.
- **Regras de envio** (`domain/alert_delivery.py`), por agendamento (`tenant_id`, `field_id`, `scheduled_for`):
  1. Silêncio das 21:00 às 06:00 na hora local da **fazenda**: não envia nem marca nada.
  2. Vencido (`scheduled_for <= agora`): `expired`.
  3. Pendente de agendamento que não é mais o aberto do talhão (`read.field_snapshot.scheduled_spraying_for`; nulo ou sem linha conta como "não é"): remarcado ou concluído, fica `superseded` e não sai.
  4. Só o pendente mais recente sai; os outros ficam `superseded`.
  5. Se o mais recente tem o nível do último alerta **enviado**, nada sai e ele fica `unchanged`.
  6. Vai para cada contato de `core.producer_contacts`; sem contato, continua pendente e loga `WARNING`.
- **Entrega pelo menos uma vez:** `sent_at` só depois de o canal retornar sem erro para todos os contatos. Falha do canal: loga, continua pendente, a próxima passada tenta de novo.
- **Concorrência:** a passada trava cada agendamento com `pg_try_advisory_lock` (sessão); quem não consegue pula o agendamento inteiro. Dois notifiers não enviam o mesmo alerta nem repartem os pendentes de um agendamento (o "só o mais recente" vale sob concorrência). Cada `UPDATE` de marcação é confirmado na hora, sem transação em volta da passada: uma falha no agendamento N não desfaz as marcações dos anteriores.
- **Agendamento reaberto (CA17):** alerta `superseded` não conta como "último alerta" para o anti-spam (`last.sql` o ignora). Se o agendamento é remarcado e depois volta ao horário original, ele é reavaliado contra o último alerta **não** substituído (ou como primeiro alerta), e o worker grava de novo o nível que o produtor nunca recebeu. Só o `superseded` de remarcação muda a decisão: o do "só o mais recente" sempre tem um alerta mais novo do mesmo agendamento, que é o que o `last.sql` acha. Sem `superseded` de remarcação, o anti-spam decide igual à `main`. O anti-spam passou a ler um estado que o envio grava (ADR-0028).
- **Agendamento que alterna entre a coleta e a passada:** cada reabertura grava de novo o mesmo nível (e um `pg_notify`), e a passada o marca `superseded` se o agendamento já mudou de novo. Linhas a mais em `core.alerts`, nenhuma mensagem a mais para o produtor.
- **Conexão autocommit:** `AlertRepository.claim` recusa (`ValueError`) conexão sem autocommit, porque o lock de sessão e a marcação confirmada na hora dependem disso.
- **V0015:** `product`, `product_class`, `equipment` (o que valia no snapshot da decisão; o texto usa o gravado), `skipped_at` e `skip_reason`, CHECK de que `sent_at` e `skipped_at` não coexistem e índice parcial de pendentes `sent_at IS NULL AND skipped_at IS NULL`.
- **Texto por template** (`domain/alert_text.py`), só com o que está gravado (inclusive as violações de `core.alert_violations`); avisos de produto sem bula cadastrada, de equipamento vazio e de drone fora de bula (ADR-0024).
- **CLI:** `agv alerts send` faz uma passada e mostra enviados, segurados e pulados.

## Consequências
- **Ordem de deploy:** aplicar a V0015 (`scripts/migrate.py`) **antes** de subir o worker novo. Com o worker novo e o banco na V0014, a leitura do último alerta falha (coluna `skip_reason` inexistente; o snapshot já foi atualizado), a mensagem volta à fila e cai na DLQ na 3ª vez (nada se perde; basta o redrive).
- **Reentrega multiplicada por contato:** resolvida pelo ADR-0038. A entrega é gravada por contato (`core.alert_deliveries`) e a falha de um contato não reenvia aos que já receberam; a falha permanente repete só para ele, a cada passada, até o agendamento vencer.
- **Piora na madrugada pode se perder:** agendamento que vence antes das 06:00 com piora gravada no silêncio vira `expired` e não sai (o silêncio não tem exceção; a sugestão de horário fica entre 6h e 18h, ADR-0024). Decisão do Carlos.
- Se o processo cair entre o envio e o `UPDATE sent_at`, o alerta sai de novo; só aquele contato recebe de novo (a entrega é gravada por contato, ADR-0038); os demais não.
- O lock do agendamento fica preso durante o envio: no console é instantâneo; no WhatsApp, chamada lenta segura o lock (timeout de 10 s por chamada, ADR-0038).
- `LISTEN` precisa de conexão de sessão: não funciona atrás de pgbouncer em modo transação.
- Alertas anteriores à V0015 têm equipamento nulo, e o texto pergunta o equipamento.
- A espera é fatiada em 1 s para o SIGTERM encerrar o processo sem esperar os 300 s.

## Alternativas consideradas
- **Polling a cada 30 s:** mais simples e basta para o produto; o gatilho foi escolhido para treinar o padrão "evento + varredura".
- **Enviar dentro do worker:** descartado pelo ADR-0028.
