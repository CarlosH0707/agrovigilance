-- Último alerta do agendamento: é contra ele que o anti-spam compara (ADR-0028).
SELECT level, created_at
FROM core.alerts
WHERE tenant_id = %(tenant_id)s
  AND field_id = %(field_id)s
  AND scheduled_for = %(scheduled_for)s
ORDER BY created_at DESC, id DESC
LIMIT 1
