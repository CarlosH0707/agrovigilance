"""Cliente da Open-Meteo: busca a previsão horária e a quebra em uma leitura por hora."""

import json
import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen

from agrovigilance.domain import weather_forecast
from agrovigilance.domain.weather_reading import WeatherReading

DEFAULT_URL = "https://api.open-meteo.com/v1/forecast"
# Fica no código, e não no env: as regras de alerta dependem exatamente dessas variáveis.
HOURLY = ("temperature_2m", "relative_humidity_2m", "precipitation_probability", "wind_speed_10m")


# 7 dias (ADR-0025): sugestão de horário só até 72 h; o resto serve de tendência.
FORECAST_DAYS = 7


def fetch_forecast(
    latitude: float, longitude: float, forecast_days: int = FORECAST_DAYS
) -> dict[str, Any]:
    query = urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(HOURLY),
            "timezone": "UTC",  # horários sem sufixo, mas em UTC
            "forecast_days": forecast_days,
        }
    )
    url = os.environ.get("OPEN_METEO_URL", DEFAULT_URL)  # ex.: endpoint pago ou um mock
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"OPEN_METEO_URL precisa começar por http:// ou https://: {url!r}")
    with urlopen(f"{url}?{query}", timeout=10) as response:  # noqa: S310 - esquema checado acima
        return json.load(response)


def parse_forecast(
    response: dict[str, Any], tenant_id: str, field_id: str, fetched_at: datetime
) -> list[WeatherReading]:
    """Uma leitura por hora; o payload é a resposta como veio, com `hourly` recortado na hora.

    Levanta `ValueError` se qualquer hora não passar na regra do worker (ADR-0031): nada é gravado.
    """
    hourly = response["hourly"]
    meta = {k: v for k, v in response.items() if k != "hourly"}
    if not hourly["time"]:
        raise ValueError("resposta sem nenhuma hora")
    readings = []
    for i, time in enumerate(hourly["time"]):
        hour = {name: values[i] for name, values in hourly.items()}
        payload = {**meta, "hourly": hour}
        weather_forecast.validate(payload)
        readings.append(
            WeatherReading(
                tenant_id=tenant_id,
                field_id=field_id,
                target_hour=datetime.fromisoformat(time).replace(tzinfo=UTC),
                fetched_at=fetched_at,
                payload=payload,
            )
        )
    return readings
