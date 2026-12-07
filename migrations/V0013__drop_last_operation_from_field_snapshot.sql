-- O último apontamento não é lido por ninguém; o dado é derivado de core e dá para recalcular (ADR-0022).
ALTER TABLE read.field_snapshot
    DROP COLUMN last_operation_type,
    DROP COLUMN last_operation_at;
