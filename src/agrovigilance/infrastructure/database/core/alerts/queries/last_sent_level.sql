-- Nível do último alerta enviado do agendamento: é contra ele que "sem novidade" compara.
SELECT level
FROM core.alerts
WHERE tenant_id = %(tenant_id)s
  AND field_id = %(field_id)s
  AND scheduled_for = %(scheduled_for)s
  AND sent_at IS NOT NULL
ORDER BY sent_at DESC, created_at DESC, id DESC
LIMIT 1
