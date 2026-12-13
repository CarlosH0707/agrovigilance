INSERT INTO core.alert_deliveries (alert_id, phone, channel, provider_message_id, sent_at)
VALUES (%(alert_id)s, %(phone)s, %(channel)s, %(provider_message_id)s, %(sent_at)s)
ON CONFLICT (alert_id, phone) DO NOTHING
