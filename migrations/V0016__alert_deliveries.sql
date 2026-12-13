-- Entrega de alerta por contato (ADR-0038): uma linha por (alerta, telefone) que recebeu a mensagem.
-- Base do reenvio só a quem falta e do custo (`agv alerts cost`).
CREATE TABLE core.alert_deliveries (
    id                  uuid        PRIMARY KEY DEFAULT uuidv7(),
    alert_id            uuid        NOT NULL REFERENCES core.alerts (id),
    phone               text        NOT NULL,
    channel             text        NOT NULL CHECK (channel IN ('console', 'whatsapp')),
    provider_message_id text,
    sent_at             timestamptz NOT NULL,
    UNIQUE (alert_id, phone)
);

CREATE INDEX ON core.alert_deliveries (sent_at) WHERE channel = 'whatsapp';
