-- Uma decisão de alerta por talhão de cada vez, até o fim da transação (ADR-0028).
SELECT pg_advisory_xact_lock(hashtextextended('alerts:' || %(tenant_id)s || ':' || %(field_id)s, 0))
