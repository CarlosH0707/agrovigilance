-- Agendamentos com alerta pendente (só os de talhão cadastrado); sem lock: ele vem depois, por agendamento.
SELECT DISTINCT a.tenant_id, a.field_id, a.scheduled_for
FROM core.alerts a
JOIN core.fields f ON f.producer_id::text = a.tenant_id AND f.field_id = a.field_id
WHERE a.sent_at IS NULL AND a.skipped_at IS NULL
ORDER BY a.tenant_id, a.field_id, a.scheduled_for
