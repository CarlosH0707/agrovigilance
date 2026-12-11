UPDATE core.alerts SET skipped_at = %(now)s, skip_reason = %(reason)s WHERE id = %(alert_id)s
