"""Repositório de core.alert_violations; o SQL fica em queries/, um arquivo por query (ADR-0028)."""

from pathlib import Path
from uuid import UUID

import psycopg

from agrovigilance.domain.spraying_window import Violation
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
INSERT = read_query(QUERIES / "insert.sql")


class AlertViolationRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def insert_all(self, alert_id: UUID, violations: tuple[Violation, ...]) -> None:
        """Grava os motivos do alerta; roda dentro da transação de quem grava o alerta."""
        for v in violations:
            self.conn.execute(
                INSERT,
                {
                    "alert_id": alert_id,
                    "target_hour": v.target_hour,
                    "condition": v.condition,
                    "value": v.value,
                    "bound_kind": v.bound.kind.value,
                    "bound_ideal": v.bound.ideal,
                    "bound_tolerable": v.bound.tolerable,
                    "severity": v.severity.value,
                    "reason": v.bound.reason,
                    "source": v.bound.source,
                },
            )
