"""Repositório de core.alert_deliveries (ADR-0038); o SQL fica em queries/."""

from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
DELIVERED = read_query(QUERIES / "delivered.sql")
INSERT = read_query(QUERIES / "insert.sql")
COUNT_SINCE = read_query(QUERIES / "count_since.sql")


class AlertDeliveryRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn  # a mesma conexão autocommit do claim: cada entrega confirma na hora

    def delivered(self, alert_id: Any) -> set[str]:
        return {r[0] for r in self.conn.execute(DELIVERED, {"alert_id": alert_id}).fetchall()}

    def record(
        self, alert_id: Any, phone: str, channel: str, provider_id: str | None, now: datetime
    ) -> None:
        self.conn.execute(
            INSERT,
            {
                "alert_id": alert_id,
                "phone": phone,
                "channel": channel,
                "provider_message_id": provider_id,
                "sent_at": now,
            },
        )

    def count(self, channel: str, since: datetime | None) -> int:
        row = self.conn.execute(COUNT_SINCE, {"channel": channel, "since": since}).fetchone()
        return row[0] if row else 0
