"""Hora fixa, agendamento e leitura de core.alerts compartilhados por integração e contratos."""

from datetime import UTC, datetime, timedelta

NOW = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
SCHEDULED = NOW + timedelta(hours=5)


def alerts(conn):
    return conn.execute(
        "SELECT level, suggested_start, created_at FROM core.alerts ORDER BY created_at"
    ).fetchall()
