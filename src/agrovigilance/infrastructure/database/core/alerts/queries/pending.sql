-- Pendentes de um agendamento, com o que o texto precisa e se ele ainda é o agendamento em aberto (CA16).
SELECT a.id, a.tenant_id, a.field_id, f.name, fm.timezone, a.scheduled_for, a.level,
       a.suggested_start, a.created_at, a.product, a.product_class, a.equipment,
       s.scheduled_spraying_for IS NOT DISTINCT FROM a.scheduled_for
         AND s.scheduled_spraying_for IS NOT NULL AS schedule_open
FROM core.alerts a
JOIN core.fields f ON f.producer_id::text = a.tenant_id AND f.field_id = a.field_id
JOIN core.farms fm ON fm.id = f.farm_id
LEFT JOIN read.field_snapshot s ON s.tenant_id = a.tenant_id AND s.field_id = a.field_id
WHERE a.sent_at IS NULL AND a.skipped_at IS NULL
  AND a.tenant_id = %(tenant_id)s AND a.field_id = %(field_id)s AND a.scheduled_for = %(scheduled_for)s
ORDER BY a.created_at, a.id
