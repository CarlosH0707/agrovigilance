"""Repositório de core.weather_forecasts; o SQL fica em queries/, um arquivo por query."""

from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import psycopg

from agrovigilance.domain.weather_forecast import WeatherForecast
from agrovigilance.infrastructure.database.sql import read_query

QUERIES = Path(__file__).parent / "queries"
INSERT = read_query(QUERIES / "insert.sql")


class WeatherForecastRepository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def insert_all(self, items: Sequence[WeatherForecast]) -> None:
        with self.conn.transaction():  # coleta pela metade nunca fica no core (ADR-0034)
            for item in items:
                self.conn.execute(INSERT, asdict(item))
