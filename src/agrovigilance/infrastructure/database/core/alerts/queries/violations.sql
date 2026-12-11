SELECT alert_id, target_hour, condition, value, bound_kind, bound_ideal, bound_tolerable,
       severity, reason, source
FROM core.alert_violations
WHERE alert_id = ANY(%(alert_ids)s)
ORDER BY target_hour, condition
