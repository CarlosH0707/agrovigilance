SELECT count(*) FROM core.alert_deliveries
WHERE channel = %(channel)s AND (%(since)s::timestamptz IS NULL OR sent_at >= %(since)s)
