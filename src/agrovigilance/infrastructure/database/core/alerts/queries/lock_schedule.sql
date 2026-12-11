-- Lock de sessão por agendamento (ADR-0037): quem não consegue pula o agendamento inteiro, para dois
-- notifiers não repartirem os pendentes dele (a regra "só o mais recente" é por agendamento).
SELECT pg_try_advisory_lock(hashtextextended(
    'alert-delivery:' || %(tenant_id)s || ':' || %(field_id)s || ':'
    || extract(epoch FROM %(scheduled_for)s::timestamptz)::text, 0))
