-- O ciclo do status do raw vira lista fechada no banco (ADR-0019): `received` → `processed` | `rejected`.
ALTER TABLE raw.field_events
    ADD CONSTRAINT field_events_status_check CHECK (status IN ('received', 'processed', 'rejected'));
ALTER TABLE raw.open_meteo_events
    ADD CONSTRAINT open_meteo_events_status_check CHECK (status IN ('received', 'processed', 'rejected'));
