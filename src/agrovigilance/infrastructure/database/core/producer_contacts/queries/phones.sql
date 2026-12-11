SELECT phone
FROM core.producer_contacts
WHERE producer_id::text = %(tenant_id)s
ORDER BY created_at, id
