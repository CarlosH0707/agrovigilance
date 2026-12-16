# 0038. WhatsAppChannel, entrega por contato e custo

- **Status:** aceita
- **Data:** 2026-12-11

## Contexto
O notifier (ADR-0037) decide o que enviar, mas só sabia entregar pelo console. A Fase 4 manda o alerta ao produtor pelo WhatsApp (Cloud API oficial da Meta, ADR-0005). Dois problemas vêm junto: a falha de um contato reenviava a quem já recebeu (cada mensagem custa), e não havia como ver o custo.

## Decisão
- **Conteúdo num dono só:** `domain/alert_text.render(alert)` devolve `AlertMessage` (talhão, data/hora, recomendação e detalhes); `.text()` é o texto de hoje, byte a byte. O canal só formata. O texto segue de template, só com o que está gravado (ADR-0020).
- **Port `Channel`:** `send(phone, message) -> str | None` (id da mensagem no provedor) e `name`. Port novo `Deliveries` (`delivered`, `record`). `send_pending` manda para os contatos sem entrega, grava cada sucesso na hora e só marca `sent_at` quando não falta ninguém.
- **`core.alert_deliveries` (V0016):** `alert_id` (FK), `phone`, `channel` (`console`/`whatsapp`), `provider_message_id`, `sent_at`; UNIQUE `(alert_id, phone)`. O console também grava.
- **`WhatsAppChannel`** com `urllib` (como o cliente da Open-Meteo): `POST {WHATSAPP_API_URL}/{WHATSAPP_PHONE_NUMBER_ID}/messages` com Bearer, template `utility` (`WHATSAPP_TEMPLATE`, `WHATSAPP_TEMPLATE_LANG`) e 4 parâmetros do corpo: talhão, data/hora, recomendação, detalhes unidos por `; `. Parâmetros sem quebra de linha, tab ou mais de 4 espaços seguidos, nunca vazios (`-`); corpo de até 1024 caracteres (os detalhes são cortados e terminam em `…`). Timeout de 10 s por chamada. Erro HTTP, timeout ou resposta sem `messages[0].id` é falha daquele contato; o log traz o status e o código de erro da Meta, nunca o token.
- **Fábrica pelo ambiente** (`channels/factory.channel_from_env`), chamada ao subir o notifier e o `agv alerts send`: `ALERT_CHANNEL` (padrão `console`); `whatsapp` sem `WHATSAPP_TOKEN` ou `WHATSAPP_PHONE_NUMBER_ID`, ou valor desconhecido, encerra o processo com mensagem clara antes de qualquer passada.
- **Custo:** `agv alerts cost [--since AAAA-MM-DD]` mostra as entregas de WhatsApp e `entregas × WHATSAPP_PRICE_BRL` (padrão 0.035).

## Consequências
- Falha parcial não reenvia a quem já recebeu. Só a queda do processo ou do banco entre o 2xx e o `INSERT` da entrega duplica, e só para aquele contato (a falha do `INSERT` encerra a passada).
- Falha permanente (número inválido, código 131026) repete a cada passada até o agendamento vencer; mensagem que falha não é cobrada. Aceito, com log. Sem backoff nem reenvio programado.
- O template pode ser recusado ou recategorizado como marketing (~9× o custo); nome e idioma vêm do env, então dá para trocar sem deploy. O texto fixo no fim existe porque a Meta não aceita template que começa ou termina em variável.
- `WHATSAPP_API_URL` só aceita `https://`, ou `http://` para `127.0.0.1`/`localhost` (servidor falso de testes e QA); outro valor derruba a subida com `ChannelConfigError`. Redirect (3xx) da API é falha do contato e nunca é seguido, para o token não ir a outro host. `WHATSAPP_TOKEN` e `WHATSAPP_PHONE_NUMBER_ID` valem sem espaços nas pontas.
- A versão do Graph API fica no `WHATSAPP_API_URL`. O preço de R$ 0,035 por utility é de fontes não oficiais: conferir na tabela da Meta.
- Fora do escopo: receber mensagens e a janela de 24 h (Fase 4, itens 2 e 3), webhook de status/billing, token permanente de system user.
- Ordem de deploy: aplicar a V0016 antes de subir o notifier novo.

## Alternativas consideradas
- **`Channel.send(phone, alert)` com cada canal renderizando:** o conteúdo ficaria em dois lugares.
- **Um parâmetro só com o texto achatado:** template quase todo variável, com mais chance de a Meta recusar ou recategorizar para marketing.
- **Biblioteca HTTP nova:** `urllib` basta e não cria dependência.
