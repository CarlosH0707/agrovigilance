-- O que a regra da janela precisa do talhão (ADR-0028).
SELECT forecast, scheduled_spraying_for, scheduled_product, scheduled_product_class,
       scheduled_equipment
FROM read.field_snapshot
WHERE tenant_id = %(tenant_id)s AND field_id = %(field_id)s
