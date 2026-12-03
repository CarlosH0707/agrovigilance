"""Anti-spam no banco (ADR-0028): decisão atômica e alerta com os motivos."""

from datetime import timedelta

import psycopg
import pytest

from agrovigilance.domain.alert_policy import should_alert
from agrovigilance.domain.spraying_profile import Bound, BoundKind, Severity
from agrovigilance.domain.spraying_window import Assessment, Level, Violation
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from tests.fixtures.alerts import NOW, SCHEDULED, alerts

pytestmark = pytest.mark.integration

WIND = Bound(BoundKind.MAX, 10, None, reason="deriva", source="Antuniassi")
TOO_WINDY = Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING)


def record(conn, tenant, assessment, now=NOW):
    return AlertRepository(conn).record_if(
        tenant, "f1", assessment, now, lambda last: should_alert(assessment, last, now)
    )


def test_alert_is_saved_with_its_reasons_and_not_repeated(conn, tenant):
    postpone = Assessment(Level.POSTPONE, SCHEDULED, (TOO_WINDY,), SCHEDULED + timedelta(hours=3))

    assert record(conn, tenant, postpone)
    assert not record(conn, tenant, postpone, NOW + timedelta(minutes=10))

    assert alerts(conn) == [("postpone", SCHEDULED + timedelta(hours=3), NOW)]
    assert conn.execute(
        "SELECT condition, value, bound_kind, bound_ideal, bound_tolerable, severity, reason"
        " FROM core.alert_violations"
    ).fetchall() == [("wind_max_kmh", 14.2, "max", 10, None, "blocking", "deriva")]


def test_each_schedule_has_its_own_history(conn, tenant):
    assert record(conn, tenant, Assessment(Level.OK, SCHEDULED, ()))
    assert record(conn, tenant, Assessment(Level.OK, SCHEDULED + timedelta(hours=1), ()))
    assert len(alerts(conn)) == 2


def test_alert_without_all_its_reasons_is_not_saved(conn, tenant):
    # Mesma hora e condição duas vezes quebra a PK das violações: o alerta não pode ficar sozinho.
    broken = Assessment(Level.NO_WINDOW, SCHEDULED, (TOO_WINDY, TOO_WINDY))
    with pytest.raises(psycopg.errors.UniqueViolation):
        record(conn, tenant, broken)
    assert alerts(conn) == []


def test_postpone_needs_a_suggestion(conn, tenant):
    with pytest.raises(psycopg.errors.CheckViolation):
        record(conn, tenant, Assessment(Level.POSTPONE, SCHEDULED, (TOO_WINDY,)))
