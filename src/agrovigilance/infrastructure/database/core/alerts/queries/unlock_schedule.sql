SELECT pg_advisory_unlock(hashtextextended(
    'alert-delivery:' || %(tenant_id)s || ':' || %(field_id)s || ':'
    || extract(epoch FROM %(scheduled_for)s::timestamptz)::text, 0))
