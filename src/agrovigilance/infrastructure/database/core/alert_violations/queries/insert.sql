INSERT INTO core.alert_violations (
    alert_id, target_hour, condition, value, bound_kind, bound_ideal, bound_tolerable,
    severity, reason, source
)
VALUES (
    %(alert_id)s, %(target_hour)s, %(condition)s, %(value)s, %(bound_kind)s, %(bound_ideal)s,
    %(bound_tolerable)s, %(severity)s, %(reason)s, %(source)s
)
