"""Repositório de core.alerts; o SQL fica em queries/, um arquivo por query (ADR-0028)."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import psycopg

from agrovigilance.domain.alert_policy import LastAlert
from agrovigilance.domain.spraying_window import Assessment, Level
from agrovigilance.infrastructure.database.core.alert_violations.repository import (
    AlertViolationRepository,
)
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
LOCK_FIELD = read_query(QUERIES / "lock_field.sql")
LAST = read_query(QUERIES / "last.sql")
INSERT = read_query(QUERIES / "insert.sql")


class AlertRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        self.violations = AlertViolationRepository(conn)  # mesma conexão: mesma transação

    def record_if(
        self,
        tenant_id: str,
        field_id: str,
        assessment: Assessment,
        now: datetime,
        decide: Callable[[LastAlert | None], bool],
    ) -> bool:
        key = {"tenant_id": tenant_id, "field_id": field_id}
        # Lock + leitura + gravação na mesma transação: dois workers não decidem em paralelo,
        # e o alerta nunca fica sem os motivos.
        with self.conn.transaction():
            self.conn.execute(LOCK_FIELD, key)
            row = self.conn.execute(
                LAST, {**key, "scheduled_for": assessment.scheduled_for}
            ).fetchone()
            last = None if row is None else LastAlert(Level(row[0]), row[1])
            if not decide(last):
                return False
            [(alert_id,)] = self.conn.execute(
                INSERT,
                {
                    **key,
                    "scheduled_for": assessment.scheduled_for,
                    "level": assessment.level.value,
                    "suggested_start": assessment.suggested_start,
                    "created_at": now,
                },
            ).fetchall()
            self.violations.insert_all(alert_id, assessment.violations)
        return True
