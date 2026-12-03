-- Leitura por talhão do refresh do snapshot (ADR-0022) passa a usar índice no core;
-- saem os 4 índices do raw que nenhuma query usa. Só índices: nenhum dado muda.
CREATE INDEX weather_forecasts_field_hour_idx
    ON core.weather_forecasts (tenant_id, field_id, target_hour, fetched_at DESC);
CREATE INDEX field_operations_field_occurred_idx
    ON core.field_operations (tenant_id, field_id, occurred_at DESC);

DROP INDEX raw.open_meteo_events_field_occurred_idx;
DROP INDEX raw.open_meteo_events_payload_idx;
DROP INDEX raw.field_events_field_occurred_idx;
DROP INDEX raw.field_events_payload_idx;
