"""Repositório de read.field_snapshot; o SQL fica em queries/, um arquivo por query."""

from pathlib import Path

import psycopg

from agrovigilance.domain.spraying_window import HourForecast, SprayingSnapshot

QUERIES = Path(__file__).parent / "queries"
REFRESH = (QUERIES / "refresh.sql").read_text(encoding="utf-8")
GET = (QUERIES / "get.sql").read_text(encoding="utf-8")


class FieldSnapshotRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def refresh(self, tenant_id: str, field_id: str) -> None:
        self.conn.execute(REFRESH, {"tenant_id": tenant_id, "field_id": field_id})

    def get(self, tenant_id: str, field_id: str) -> SprayingSnapshot | None:
        row = self.conn.execute(GET, {"tenant_id": tenant_id, "field_id": field_id}).fetchone()
        if row is None:
            return None
        forecast, scheduled_for, product, product_class, equipment = row
        return SprayingSnapshot(
            [HourForecast.from_snapshot(item) for item in forecast],
            scheduled_for,
            product,
            product_class,
            equipment,
        )
