INSERT INTO core.alerts (tenant_id, field_id, scheduled_for, level, suggested_start, created_at)
VALUES (
    %(tenant_id)s, %(field_id)s, %(scheduled_for)s, %(level)s, %(suggested_start)s, %(created_at)s
)
RETURNING id
