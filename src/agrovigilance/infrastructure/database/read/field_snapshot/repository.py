"""Repositório de read.field_snapshot; o SQL fica em queries/, um arquivo por query."""

from pathlib import Path

import psycopg

from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_window import HourForecast, SprayingSnapshot
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
REFRESH = read_query(QUERIES / "refresh.sql")
GET = read_query(QUERIES / "get.sql")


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
            ProductClass(product_class) if product_class else None,
            Equipment(equipment) if equipment else None,
        )
