-- Acorda o notifier; só chega a quem escuta depois do commit da transação do alerta (ADR-0037).
SELECT pg_notify('core_alerts', %(alert_id)s)
