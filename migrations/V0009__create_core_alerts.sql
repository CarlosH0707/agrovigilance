-- Alertas da janela de pulverização decididos pelo anti-spam (ADR-0028).
-- Só registra; o envio marca sent_at (outbox do canal).
CREATE TABLE core.alerts (
    id              uuid        PRIMARY KEY DEFAULT uuidv7(),
    tenant_id       text        NOT NULL,
    field_id        text        NOT NULL,
    scheduled_for   timestamptz NOT NULL,  -- o agendamento avaliado: o anti-spam compara dentro dele
    level           text        NOT NULL CHECK (level IN ('ok', 'attention', 'postpone', 'no_window')),
    suggested_start timestamptz,           -- só no 'postpone'
    created_at      timestamptz NOT NULL,  -- relógio do worker, o mesmo que a regra usou
    sent_at         timestamptz,           -- nulo: ainda não enviado
    CHECK ((level = 'postpone') = (suggested_start IS NOT NULL))
);
CREATE INDEX ON core.alerts (tenant_id, field_id, scheduled_for, created_at DESC);
CREATE INDEX ON core.alerts (created_at) WHERE sent_at IS NULL;

-- Por que o alerta saiu: uma linha por limite fora do ideal, com o limite como estava na decisão.
CREATE TABLE core.alert_violations (
    alert_id        uuid             NOT NULL REFERENCES core.alerts (id),
    target_hour     timestamptz      NOT NULL,
    condition       text             NOT NULL,  -- campo do perfil (ex.: 'wind_max_kmh') ou 'rain_same_day'
    value           double precision NOT NULL,
    bound_kind      text             NOT NULL CHECK (bound_kind IN ('min', 'max')),
    bound_ideal     double precision NOT NULL,
    bound_tolerable double precision,
    severity        text             NOT NULL CHECK (severity IN ('tolerable', 'blocking')),
    reason          text             NOT NULL,
    source          text             NOT NULL,
    PRIMARY KEY (alert_id, target_hour, condition)
);
