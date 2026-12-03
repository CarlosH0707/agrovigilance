from datetime import UTC, datetime
from uuid import uuid4

import pytest

from agrovigilance.domain.weather_forecast import EXPECTED_UNITS, from_raw, validate

FETCHED = datetime(2026, 11, 25, 12, 0, 5, tzinfo=UTC)


def payload(**overrides):
    # Formato que o client grava no raw: metadados + `hourly` recortado em uma hora.
    base = {
        "utc_offset_seconds": 0,
        "hourly_units": {
            "time": "iso8601",
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "precipitation_probability": "%",
            "wind_speed_10m": "km/h",
        },
        "hourly": {
            "time": "2026-11-26T15:00",
            "temperature_2m": 28.4,
            "relative_humidity_2m": 61,
            "precipitation_probability": 10,
            "wind_speed_10m": 7.2,
        },
    }
    return {**base, **overrides}


def test_converts_raw_hour_to_typed_forecast_in_utc():
    raw_id = uuid4()
    forecast = from_raw(raw_id, "t1", "f1", FETCHED, payload())

    assert forecast.raw_event_id == raw_id
    assert forecast.target_hour == datetime(2026, 11, 26, 15, tzinfo=UTC)
    assert forecast.fetched_at == FETCHED
    assert forecast.temperature_c == 28.4
    assert forecast.relative_humidity_pct == 61
    assert forecast.precipitation_probability_pct == 10
    assert forecast.wind_speed_kmh == 7.2


def test_missing_value_stays_null():
    hour = {**payload()["hourly"], "wind_speed_10m": None}
    assert from_raw(uuid4(), "t1", "f1", FETCHED, payload(hourly=hour)).wind_speed_kmh is None


def test_refuses_non_utc_payload():
    with pytest.raises(ValueError, match="UTC"):
        from_raw(uuid4(), "t1", "f1", FETCHED, payload(utc_offset_seconds=-10800))


def test_refuses_unexpected_unit():
    units = {**payload()["hourly_units"], "wind_speed_10m": "m/s"}
    with pytest.raises(ValueError, match="wind_speed_10m"):
        from_raw(uuid4(), "t1", "f1", FETCHED, payload(hourly_units=units))


def _without(d, key):
    return {k: v for k, v in d.items() if k != key}


def invalid_payloads():
    """Variantes dos CA1-CA4 (e fuso no `time`); o mesmo conjunto vale para `validate` e `from_raw`."""
    base = payload()
    hour, units = base["hourly"], base["hourly_units"]
    cases = {
        "offset_missing": _without(base, "utc_offset_seconds"),
        "offset_not_utc": payload(utc_offset_seconds=-10800),
        "units_missing": _without(base, "hourly_units"),
        "unit_other": payload(hourly_units={**units, "wind_speed_10m": "m/s"}),
        "unit_of_one_variable_missing": payload(hourly_units=_without(units, "temperature_2m")),
        "time_with_offset": payload(hourly={**hour, "time": "2026-11-26T15:00-03:00"}),
        "time_with_z": payload(hourly={**hour, "time": "2026-11-26T15:00Z"}),
        "time_not_iso": payload(hourly={**hour, "time": "ontem"}),
        "time_missing": payload(hourly=_without(hour, "time")),
        "value_string": payload(hourly={**hour, "temperature_2m": "abc"}),
        "value_nan": payload(hourly={**hour, "temperature_2m": float("nan")}),
        "value_inf": payload(hourly={**hour, "temperature_2m": float("inf")}),
        "offset_bool": payload(utc_offset_seconds=False),
        "units_not_dict": payload(hourly_units=["°C"]),
        "value_bool": payload(hourly={**hour, "relative_humidity_2m": True}),
    }
    for name in EXPECTED_UNITS:
        cases[f"variable_missing_{name}"] = payload(hourly=_without(hour, name))
    return cases


@pytest.mark.parametrize("name", list(invalid_payloads()))
def test_ca1_ca4_validate_refuses_invalid_payload(name):
    with pytest.raises(ValueError):
        validate(invalid_payloads()[name])


@pytest.mark.parametrize("name", list(invalid_payloads()))
def test_ca7_from_raw_refuses_the_same_invalid_payloads(name):
    with pytest.raises(ValueError):
        from_raw(uuid4(), "t1", "f1", FETCHED, invalid_payloads()[name])


def test_validate_accepts_valid_payload_and_null_values():
    validate(payload())
    validate(payload(hourly={**payload()["hourly"], **dict.fromkeys(EXPECTED_UNITS)}))


def test_validate_accepts_int_and_float_values():
    validate(payload(hourly={**payload()["hourly"], "temperature_2m": 28, "wind_speed_10m": 7.5}))


def test_ca4_from_raw_keeps_all_null_hour():
    hour = {"time": "2026-11-26T15:00", **dict.fromkeys(EXPECTED_UNITS)}
    forecast = from_raw(uuid4(), "t1", "f1", FETCHED, payload(hourly=hour))
    assert forecast.temperature_c is None
    assert forecast.wind_speed_kmh is None
