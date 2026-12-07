"""Fuso da propriedade (V0014, CA11): só nome IANA exato entra em core.farms."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
import pytest
from psycopg import errors

from scripts.migrate import migrate
from tests.integration.migrations_helper import migrate_up_to

pytestmark = pytest.mark.integration

REFUSED = [
    "BRT",
    "UTC+3",
    "-03",
    "america/sao_paulo",
    "AMERICA/SAO_PAULO",
    "America/Vitoria_do_Nada",
    "UT",
    "localtime",
    "posixrules",
    "Factory",
]
ACCEPTED = [
    "America/Sao_Paulo",
    "America/Cuiaba",
    "America/Manaus",
    "America/Noronha",
    "America/Rio_Branco",
    "UTC",
]
BAD_TIMEZONE = (errors.CheckViolation, errors.InvalidParameterValue)


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        yield conn


def producer(conn):
    return conn.execute("INSERT INTO core.producers (name) VALUES ('F') RETURNING id").fetchone()[0]


def farm(conn, producer_id, timezone):
    return conn.execute(
        "INSERT INTO core.farms (producer_id, name, region, timezone)"
        " VALUES (%s, 'Sede', 'ES', %s) RETURNING id",
        (producer_id, timezone),
    ).fetchone()[0]


@pytest.mark.parametrize("timezone", REFUSED)
def test_ca11_insert_refuses_a_name_that_is_not_exactly_iana(conn, timezone):
    with pytest.raises(BAD_TIMEZONE):
        farm(conn, producer(conn), timezone)


@pytest.mark.parametrize("timezone", REFUSED)
def test_ca11_update_refuses_a_name_that_is_not_exactly_iana(conn, timezone):
    farm_id = farm(conn, producer(conn), "America/Sao_Paulo")
    with pytest.raises(BAD_TIMEZONE):
        conn.execute("UPDATE core.farms SET timezone = %s WHERE id = %s", (timezone, farm_id))


@pytest.mark.parametrize("timezone", ACCEPTED)
def test_ca11_accepts_iana_names(conn, timezone):
    farm_id = farm(conn, producer(conn), timezone)
    assert conn.execute("SELECT timezone FROM core.farms WHERE id = %s", (farm_id,)).fetchone() == (
        timezone,
    )


def test_ca11_every_name_the_database_accepts_builds_a_zoneinfo(conn):
    names = [r[0] for r in conn.execute("SELECT name FROM pg_timezone_names")]
    accepted = [
        n for n in names if conn.execute("SELECT core.is_iana_timezone(%s)", (n,)).fetchone()[0]
    ]
    assert len(accepted) > 400  # a varredura não é vazia
    broken = []
    for name in accepted:
        try:
            ZoneInfo(name)
        except ZoneInfoNotFoundError, ValueError, OSError:
            broken.append(name)
    assert broken == []


def test_ca11_v0014_over_a_v0013_database_keeps_valid_farms(db, tmp_path):
    migrate_up_to(db, 13, tmp_path)
    with psycopg.connect(db, autocommit=True) as conn:
        p = producer(conn)
        farm(conn, p, "America/Manaus")
        before = conn.execute("SELECT * FROM core.farms").fetchall()

        applied = migrate(db)

        assert applied[0].startswith("V0014")
        assert conn.execute("SELECT * FROM core.farms").fetchall() == before


def test_ca11_v0014_fails_clearly_on_a_v0013_database_with_a_brt_farm(db, tmp_path):
    migrate_up_to(db, 13, tmp_path)
    with psycopg.connect(db, autocommit=True) as conn:
        farm(conn, producer(conn), "BRT")

        with pytest.raises(errors.CheckViolation, match="timezone"):
            migrate(db)

        # nada pela metade: a V0014 não ficou registrada nem deixou a função para trás
        versions = [r[0] for r in conn.execute("SELECT version FROM public.schema_migrations")]
        assert "0014" not in versions
        assert conn.execute("SELECT to_regprocedure('core.is_iana_timezone(text)')").fetchone() == (
            None,
        )
        assert conn.execute("SELECT timezone FROM core.farms").fetchall() == [("BRT",)]
