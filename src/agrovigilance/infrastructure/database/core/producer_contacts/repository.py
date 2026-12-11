"""Repositório de core.producer_contacts; o SQL fica em queries/ (ADR-0026)."""

from pathlib import Path

import psycopg

from agrovigilance.infrastructure.database.sql import read_query

PHONES = read_query(Path(__file__).parent / "queries" / "phones.sql")


class ProducerContactRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def phones(self, tenant_id: str) -> list[str]:
        return [r[0] for r in self.conn.execute(PHONES, {"tenant_id": tenant_id}).fetchall()]
