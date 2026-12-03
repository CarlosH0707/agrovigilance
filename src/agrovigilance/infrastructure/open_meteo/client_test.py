import io
import json
from datetime import UTC, datetime

import pytest

from agrovigilance.domain.weather_forecast import EXPECTED_UNITS
from agrovigilance.infrastructure.open_meteo import client
from agrovigilance.infrastructure.open_meteo.client import parse_forecast

FETCHED = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
# Recorte de uma resposta real (coordenada genérica).
RESPONSE = {
    "latitude": -15.75,
    "longitude": -47.875,
    "generationtime_ms": 0.1,
    "utc_offset_seconds": 0,
    "timezone": "GMT",
    "timezone_abbreviation": "GMT",
    "elevation": 1061.0,
    "hourly_units": {
        "time": "iso8601",
        "temperature_2m": "°C",
        "relative_humidity_2m": "%",
        "precipitation_probability": "%",
        "wind_speed_10m": "km/h",
    },
    "hourly": {
        "time": ["2026-11-25T00:00", "2026-11-25T01:00"],
        "temperature_2m": [21.0, 20.5],
        "relative_humidity_2m": [60, 62],
        "precipitation_probability": [0, 5],
        "wind_speed_10m": [5.2, 7.9],
    },
}


def test_one_reading_per_hour_with_utc_target_and_sliced_payload():
    first, second = parse_forecast(RESPONSE, "t1", "f1", FETCHED)

    assert first.target_hour == datetime(2026, 11, 25, 0, 0, tzinfo=UTC)
    assert second.target_hour == datetime(2026, 11, 25, 1, 0, tzinfo=UTC)
    assert (first.tenant_id, first.field_id, first.fetched_at) == ("t1", "f1", FETCHED)
    assert second.payload["hourly"] == {
        "time": "2026-11-25T01:00",
        "temperature_2m": 20.5,
        "relative_humidity_2m": 62,
        "precipitation_probability": 5,
        "wind_speed_10m": 7.9,
    }
    assert second.payload["hourly_units"] == RESPONSE["hourly_units"]
    assert second.payload["elevation"] == 1061.0


def test_non_utc_response_is_rejected():
    with pytest.raises(ValueError):
        parse_forecast({**RESPONSE, "utc_offset_seconds": -10800}, "t1", "f1", FETCHED)


def _response(hourly=None, **overrides):
    base = {**RESPONSE, "hourly": {**RESPONSE["hourly"], **(hourly or {})}}
    return {k: v for k, v in {**base, **overrides}.items() if v is not None}


def _drop(d, key):
    return {k: v for k, v in d.items() if k != key}


def invalid_responses():
    units = RESPONSE["hourly_units"]
    cases = {
        "offset_missing": _drop(RESPONSE, "utc_offset_seconds"),
        "units_missing": _drop(RESPONSE, "hourly_units"),
        "unit_other": {**RESPONSE, "hourly_units": {**units, "wind_speed_10m": "m/s"}},
        "value_string": _response({"temperature_2m": [21.0, "abc"]}),
        "value_nan": _response({"temperature_2m": [21.0, float("nan")]}),
        "value_inf": _response({"temperature_2m": [float("inf"), 20.5]}),
        "no_hours": {"hourly": {"time": []}},
        "no_hours_with_valid_meta": _response({name: [] for name in ("time", *client.HOURLY)}),
        "value_bool": _response({"relative_humidity_2m": [True, 62]}),
        "time_with_offset": _response({"time": ["2026-11-25T00:00", "2026-11-25T01:00-03:00"]}),
    }
    for name in client.HOURLY:
        cases[f"variable_missing_{name}"] = {
            **RESPONSE,
            "hourly": _drop(RESPONSE["hourly"], name),
        }
    return cases


@pytest.mark.parametrize("name", list(invalid_responses()))
def test_ca1_ca4_invalid_response_is_rejected_whole(name):
    with pytest.raises(ValueError):
        parse_forecast(invalid_responses()[name], "t1", "f1", FETCHED)


def test_ca4_null_hour_is_accepted():
    readings = parse_forecast(
        _response({"temperature_2m": [None, 20.5], "wind_speed_10m": [5.2, None]}),
        "t1",
        "f1",
        FETCHED,
    )

    assert len(readings) == 2
    assert readings[0].payload["hourly"]["temperature_2m"] is None


def test_invalid_value_in_a_late_hour_rejects_every_hour():
    with pytest.raises(ValueError):
        parse_forecast(_response({"temperature_2m": [21.0, "abc"]}), "t1", "f1", FETCHED)


def test_hourly_matches_the_units_the_worker_expects():
    assert set(client.HOURLY) == set(EXPECTED_UNITS)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def opened(monkeypatch):
    urls = []

    def fake_urlopen(url, timeout):
        urls.append(url)
        return FakeResponse(json.dumps({"hourly": {"time": []}}).encode())

    monkeypatch.setattr(client, "urlopen", fake_urlopen)
    return urls


@pytest.mark.parametrize(
    "bad",
    [
        "file:///etc/passwd",
        "ftp://host/x",
        "",
        "HTTP://host/x",
        "HTTPS://host/x",
        "//host/x",
        " https://host/x",
        "localhost:8080/x",
        "api.open-meteo.com",
        "data:text/plain,hi",
    ],
)
def test_fetch_forecast_rejects_non_http_url_without_opening(monkeypatch, opened, bad):
    monkeypatch.setenv("OPEN_METEO_URL", bad)

    with pytest.raises(ValueError, match="OPEN_METEO_URL"):
        client.fetch_forecast(-23.5, -46.6)

    assert opened == []


@pytest.mark.parametrize("good", ["http://mock:8080/v1/forecast", "https://api.example.com/v1"])
def test_fetch_forecast_accepts_http_and_https(monkeypatch, opened, good):
    monkeypatch.setenv("OPEN_METEO_URL", good)

    assert client.fetch_forecast(-23.5, -46.6) == {"hourly": {"time": []}}
    assert opened[0].startswith(good + "?")


def test_fetch_forecast_uses_default_url_when_env_unset(monkeypatch, opened):
    monkeypatch.delenv("OPEN_METEO_URL", raising=False)

    client.fetch_forecast(-23.5, -46.6)

    assert opened[0].startswith("https://api.open-meteo.com/")
