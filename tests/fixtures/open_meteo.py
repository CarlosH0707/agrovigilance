"""Resposta da Open-Meteo e publisher no-op compartilhados pelos testes de contrato."""

from agrovigilance.infrastructure.open_meteo import client

# O que a API real devolve; de propósito não é EXPECTED_UNITS, senão o teste confiaria no lado que verifica.
# As variáveis vizinhas fazem um nome de HOURLY trocado chegar ao worker, e não morrer aqui.
API_UNITS = {
    "temperature_2m": "°C",
    "relative_humidity_2m": "%",
    "precipitation_probability": "%",
    "wind_speed_10m": "km/h",
    "precipitation": "mm",
    "wind_speed_80m": "km/h",
}
HOURS = ["2026-01-01T00:00", "2026-01-01T01:00", "2026-01-01T02:00"]


def api_response(hours=HOURS):
    return {
        "utc_offset_seconds": 0,
        "hourly_units": {"time": "iso8601", **{name: API_UNITS[name] for name in client.HOURLY}},
        "hourly": {
            "time": hours,
            **{name: [1.0, 2.0, 3.0][: len(hours)] for name in client.HOURLY},
        },
    }


class NoopPublisher:
    def publish(self, message):
        pass
