"""Repositório de core.fields; o SQL fica em queries/, um arquivo por query."""

from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import kwargs_row

from agrovigilance.domain.field import Field
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
LIST_ALL = read_query(QUERIES / "list_all.sql")
EXISTS = read_query(QUERIES / "exists.sql")
GET = read_query(QUERIES / "get.sql")


class FieldRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def list_all(self) -> list[Field]:
        with self.conn.cursor(row_factory=kwargs_row(_field)) as cur:
            rows = cur.execute(LIST_ALL).fetchall()
        return rows

    def get(self, tenant_id: str, field_id: str) -> Field | None:
        producer_id = _producer_id(tenant_id)
        if producer_id is None:
            return None
        with self.conn.cursor(row_factory=kwargs_row(_field)) as cur:
            row = cur.execute(GET, {"producer_id": producer_id, "field_id": field_id}).fetchone()
        return row

    def exists(self, tenant_id: str, field_id: str) -> bool:
        producer_id = _producer_id(tenant_id)
        if producer_id is None:
            return False
        params = {"producer_id": producer_id, "field_id": field_id}
        [(found,)] = self.conn.execute(EXISTS, params).fetchall()
        return found


def _producer_id(tenant_id: str) -> UUID | None:
    try:
        return UUID(tenant_id)
    except ValueError:  # tenant que nem é UUID não está no cadastro
        return None


def _field(**columns: Any) -> Field:
    # O banco devolve o nome do fuso; o domínio trabalha com ZoneInfo.
    return Field(**{**columns, "timezone": ZoneInfo(columns["timezone"])})
