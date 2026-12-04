"""Repositório de raw.open_meteo_events; o SQL fica em queries/, um arquivo por query."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from agrovigilance.domain.raw_event import RawEvent, RawStatus
from agrovigilance.domain.weather_reading import WeatherReading
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
INSERT = read_query(QUERIES / "insert.sql")
GET = read_query(QUERIES / "get.sql")
LIST_RECEIVED = read_query(QUERIES / "list_received.sql")
SET_STATUS = read_query(QUERIES / "set_status.sql")


class OpenMeteoEventRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def insert(self, key: str, reading: WeatherReading) -> UUID | None:
        # transaction() commita ao sair: o publish só acontece depois disso (ADR-0004).
        with self.conn.transaction():
            row = self.conn.execute(
                INSERT,
                {
                    "idempotency_key": key,
                    "tenant_id": reading.tenant_id,
                    "field_id": reading.field_id,
                    "occurred_at": reading.target_hour,  # o fato é a hora prevista
                    "payload": Jsonb(reading.payload),
                },
            ).fetchone()
        return row[0] if row else None

    def get(self, event_id: UUID) -> RawEvent | None:
        row = self.conn.execute(GET, {"id": event_id}).fetchone()
        return RawEvent(*row) if row else None

    def set_status(self, event_id: UUID, status: RawStatus) -> None:
        self.conn.execute(SET_STATUS, {"id": event_id, "status": status})

    def list_received(self, older_than: timedelta) -> list[RawEvent]:
        rows = self.conn.execute(LIST_RECEIVED, {"older_than": older_than}).fetchall()
        return [RawEvent(*row) for row in rows]
