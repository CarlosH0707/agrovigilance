-- Entrega dos alertas pelo notifier (ADR-0037): o que valia no agendamento quando o alerta foi decidido
-- (o texto usa o gravado, mesmo que o agendamento mude depois) e o motivo de um alerta pendente ser pulado.
-- Alertas anteriores a esta migration ficam com produto e equipamento nulos.
ALTER TABLE core.alerts
    ADD COLUMN product       text,
    ADD COLUMN product_class text CHECK (product_class IN ('fungicida', 'inseticida', 'herbicida', 'biologico')),
    ADD COLUMN equipment     text CHECK (equipment IN ('trator', 'drone', 'costal')),
    ADD COLUMN skipped_at    timestamptz,
    ADD COLUMN skip_reason   text CHECK (skip_reason IN ('superseded', 'unchanged', 'expired')),
    ADD CONSTRAINT alerts_skip_columns_together CHECK ((skipped_at IS NULL) = (skip_reason IS NULL)),
    ADD CONSTRAINT alerts_sent_xor_skipped CHECK (sent_at IS NULL OR skipped_at IS NULL);

-- Pendente = enviado e pulado nulos.
DROP INDEX core.alerts_created_at_idx;
CREATE INDEX ON core.alerts (created_at) WHERE sent_at IS NULL AND skipped_at IS NULL;
