# 0028. Anti-spam de alertas da janela de pulverização

- **Status:** aceita (o anti-spam ignora alertas `superseded`, que o envio grava; só os de agendamento remarcado mudam a decisão: [ADR-0037](0037-envio-de-alertas-pelo-notifier.md), CA17; o "passo 4" virou o notifier do [ADR-0037](0037-envio-de-alertas-pelo-notifier.md); a consequência "168 avaliações por coleta" mudou: a avaliação roda uma vez por coleta e talhão, [ADR-0034](0034-coleta-da-open-meteo-como-unidade-de-trabalho.md))
- **Data:** 2026-11-27

## Contexto
A regra da janela (ADR-0024) dá um nível (`ok`, `attention`, `postpone`, `no_window`) para o agendamento em aberto. A previsão é coletada de novo a cada execução do poller, e cada hora vira uma mensagem (ADR-0018), então a mesma avaliação se repete dezenas de vezes por coleta. Avisar a cada avaliação seria spam, e no WhatsApp cada mensagem proativa custa dinheiro (ADR-0007).

## Decisão
- **Onde roda:** no worker, logo depois de `snapshot.refresh()`. O worker lê o snapshot do talhão (uma consulta, ADR-0007), monta o perfil (cultura, região, produtor, produto, classe, equipamento) e chama `assess()`.
- **Regras** (`domain/alert_policy.py`), sempre por agendamento (`tenant_id`, `field_id`, `scheduled_for`):
  1. **Primeiro alerta só na véspera:** quando faltar no máximo 24 h para a hora agendada. Antes disso a previsão muda demais.
  2. **Depois, só se o nível mudar**, comparando com o último alerta daquele agendamento. Mesmo nível com outra sugestão de horário não gera alerta.
  3. **Intervalo mínimo de 4 h** entre alertas do mesmo agendamento, que só é ignorado quando a situação **piora** (`ok` < `attention` < `postpone` < `no_window`). Evita o vai e volta quando a previsão oscila na borda de um limite.
  4. Agendamento vencido ou concluído para de alertar: `assess()` devolve `None` e não há o que registrar.
- **Onde fica:** `core.alerts` (nível, `suggested_start`, `created_at`, `sent_at` nulo) e `core.alert_violations` (uma linha por motivo: hora, condição, valor, limite, motivo e fonte), com colunas tipadas e `CHECK` nas listas fechadas (migration `V0009`). Os motivos ficam gravados porque o texto do alerta precisa contar o que foi decidido naquela hora, e não um recálculo feito no envio.
- **Decisão atômica:** ler o último alerta e gravar o novo acontecem numa transação com `pg_advisory_xact_lock` por talhão. O alerta e as violações entram juntos ou não entram.
- **Este passo só registra.** O envio (`ConsoleChannel`, passo 4) lê os alertas com `sent_at IS NULL` e marca depois de enviar. A tabela faz papel de outbox, sem dual write entre decidir e notificar. O horário de silêncio (noite) é regra de envio e fica no passo 4.
- Talhão sem perfil para a cultura (ex.: milho, por enquanto) não gera alerta e não derruba a mensagem.

## Consequências
- Reentrega da mensagem é inofensiva: a nova avaliação dá o mesmo nível do último alerta, e nada é gravado.
- Cada coleta roda `assess()` uma vez por hora prevista (168 vezes). É barato e o anti-spam segura o resultado; se pesar, dá para avaliar só na última mensagem da coleta.
- A tolerância de temperatura do produtor (`core.producer_crops`) passa a entrar no perfil como ajuste de `producer`, como previsto no ADR-0024.
- O relógio da regra é o do worker (`created_at` vem dele, não do `now()` do banco), para que a regra e o que fica gravado usem o mesmo instante.
- Com mais de um worker, o advisory lock por talhão já impede dois alertas iguais.

## Alternativas consideradas
- **Payload do alerta em JSONB:** o banco não validaria nível nem violação. `core` é canônico e tem colunas tipadas (ADR-0019).
- **Não gravar as violações e recalcular no envio:** o texto poderia contradizer o nível que o anti-spam decidiu.
- **UNIQUE por (agendamento, nível):** não deixaria alertar a volta para um nível que já apareceu (ex.: `ok` → `postpone` → `ok`).
- **Janela fixa de silêncio (um alerta a cada N horas, qualquer mudança):** atrasaria o aviso de piora, que é o que mais importa.
