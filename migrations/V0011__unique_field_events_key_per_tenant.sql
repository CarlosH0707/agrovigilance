-- A chave de idempotência do webhook passa a ser única por produtor (ADR-0032): dois tenants
-- com o mesmo source_event_id não colidem mais. Evento antigo tem a mesma chave e o mesmo tenant.
ALTER TABLE raw.field_events DROP CONSTRAINT field_events_idempotency_key_key;
ALTER TABLE raw.field_events ADD CONSTRAINT field_events_tenant_key_key UNIQUE (tenant_id, idempotency_key);
