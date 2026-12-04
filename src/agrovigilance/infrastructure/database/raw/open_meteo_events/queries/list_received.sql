-- Eventos gravados e nunca processados há mais que o limite: candidatos à republicação (ADR-0033).
SELECT id, tenant_id, field_id, occurred_at, ingested_at, payload
FROM raw.open_meteo_events
WHERE status = 'received' AND ingested_at < now() - %(older_than)s
ORDER BY ingested_at
