-- Último alerta do agendamento: é contra ele que o anti-spam compara (ADR-0028).
-- Alerta 'superseded' (substituído por remarcação) não conta: se o agendamento reabre, é reavaliado (ADR-0037).
SELECT level, created_at
FROM core.alerts
WHERE tenant_id = %(tenant_id)s
  AND field_id = %(field_id)s
  AND scheduled_for = %(scheduled_for)s
  AND skip_reason IS DISTINCT FROM 'superseded'
ORDER BY created_at DESC, id DESC
LIMIT 1
