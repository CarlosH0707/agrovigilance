-- core.farms.timezone só aceita nome IANA exato (ADR-0026): o CHECK da V0007 deixava passar
-- abreviações ('BRT'), deslocamentos ('UTC+3') e caixa errada, que o Python (ZoneInfo) não monta.
-- Ficam de fora três nomes de pg_timezone_names que não são fusos de lugar: 'localtime' é o fuso da
-- máquina do servidor, 'posixrules' e 'Factory' são arquivos de apoio do tzdata.
CREATE FUNCTION core.is_iana_timezone(name text) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
        SELECT $1 NOT IN ('localtime', 'posixrules', 'Factory')
           AND EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names n WHERE n.name = $1)
    $$;

ALTER TABLE core.farms
    ADD CONSTRAINT farms_timezone_is_iana CHECK (core.is_iana_timezone(timezone));
