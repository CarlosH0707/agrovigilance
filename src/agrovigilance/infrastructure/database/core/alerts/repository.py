"""Repositório de core.alerts; o SQL fica em queries/, um arquivo por query (ADR-0028)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from agrovigilance.domain.alert_delivery import Alert, Group, SkipReason
from agrovigilance.domain.alert_policy import LastAlert
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_profile import Bound, BoundKind, Severity
from agrovigilance.domain.spraying_window import Assessment, Level, Violation
from agrovigilance.infrastructure.database.core.alert_violations.repository import (
    AlertViolationRepository,
)
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
LOCK_FIELD = read_query(QUERIES / "lock_field.sql")
LAST = read_query(QUERIES / "last.sql")
INSERT = read_query(QUERIES / "insert.sql")
NOTIFY = read_query(QUERIES / "notify.sql")
PENDING_SCHEDULES = read_query(QUERIES / "pending_schedules.sql")
LOCK_SCHEDULE = read_query(QUERIES / "lock_schedule.sql")
UNLOCK_SCHEDULE = read_query(QUERIES / "unlock_schedule.sql")
PENDING = read_query(QUERIES / "pending.sql")
LAST_SENT_LEVEL = read_query(QUERIES / "last_sent_level.sql")
VIOLATIONS = read_query(QUERIES / "violations.sql")
MARK_SENT = read_query(QUERIES / "mark_sent.sql")
MARK_SKIPPED = read_query(QUERIES / "mark_skipped.sql")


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
        *,
        product: str | None = None,
        product_class: ProductClass | None = None,
        equipment: Equipment | None = None,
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
                    "product": product,
                    "product_class": product_class.value if product_class else None,
                    "equipment": equipment.value if equipment else None,
                },
            ).fetchall()
            self.violations.insert_all(alert_id, assessment.violations)
            # O aviso só chega a quem escuta no commit; no rollback some junto com o alerta.
            self.conn.execute(NOTIFY, {"alert_id": str(alert_id)})
        return True

    @contextmanager
    def claim(self) -> Iterator[list[Group]]:
        """Trava cada agendamento pendente (advisory lock de sessão) até o fim do `with`.

        Quem não consegue o lock pula o agendamento inteiro: dois notifiers não repartem os pendentes
        dele. Sem transação em volta: cada `mark_*` confirma na hora, o que exige autocommit.
        """
        if not self.conn.autocommit:
            raise ValueError("claim exige conexão autocommit: a marcação precisa confirmar na hora")
        locked: list[dict] = []
        try:
            groups = []
            for tenant_id, field_id, scheduled_for in self.conn.execute(
                PENDING_SCHEDULES
            ).fetchall():
                key = {"tenant_id": tenant_id, "field_id": field_id, "scheduled_for": scheduled_for}
                got = self.conn.execute(LOCK_SCHEDULE, key).fetchone()
                if got is None or not got[0]:
                    continue  # outro notifier está com ele
                locked.append(key)
                group = self._group(
                    key
                )  # lido depois do lock: já vê o que o outro acabou de marcar
                if group is not None:
                    groups.append(group)
            yield groups
        finally:
            for key in locked:
                try:
                    self.conn.execute(UNLOCK_SCHEDULE, key)
                except psycopg.Error:  # conexão perdida: o Postgres solta o lock sozinho
                    break

    def _group(self, key: dict) -> Group | None:
        rows = self.conn.execute(PENDING, key).fetchall()
        if not rows:
            return None
        violations: dict[Any, list[Violation]] = {r[0]: [] for r in rows}
        for v in self.conn.execute(VIOLATIONS, {"alert_ids": list(violations)}).fetchall():
            bound = Bound(BoundKind(v[4]), v[5], v[6], reason=v[8], source=v[9])
            violations[v[0]].append(Violation(v[1], v[2], v[3], bound, Severity(v[7])))
        alerts = tuple(
            Alert(
                id=r[0],
                tenant_id=r[1],
                field_id=r[2],
                field_name=r[3],
                timezone=ZoneInfo(r[4]),
                scheduled_for=r[5],
                level=Level(r[6]),
                suggested_start=r[7],
                created_at=r[8],
                product=r[9],
                product_class=ProductClass(r[10]) if r[10] else None,
                equipment=Equipment(r[11]) if r[11] else None,
                violations=tuple(violations[r[0]]),
            )
            for r in rows
        )
        last = self.conn.execute(LAST_SENT_LEVEL, key).fetchone()
        return Group(alerts, None if last is None else Level(last[0]), schedule_open=rows[0][12])

    def mark_sent(self, alert_id: Any, now: datetime) -> None:
        self.conn.execute(MARK_SENT, {"alert_id": alert_id, "now": now})  # autocommit: confirma já

    def mark_skipped(self, alert_id: Any, reason: SkipReason, now: datetime) -> None:
        self.conn.execute(MARK_SKIPPED, {"alert_id": alert_id, "now": now, "reason": reason.value})
