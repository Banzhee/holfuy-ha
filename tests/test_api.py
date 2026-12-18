"""Tests for the Holfuy API client."""

from __future__ import annotations

from datetime import UTC, datetime

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest

from custom_components.holfuy.api import (
    HolfuyAuthError,
    HolfuyClient,
    HolfuyConnectionError,
    _records,
    parse_measurement,
)

from .conftest import API_KEY, LIVE_STATIONS, PUBLIC_STATIONS, FakeHolfuy


def test_parse_live_measurement() -> None:
    """A live record is parsed with units, UTC time and location."""
    m = parse_measurement(LIVE_STATIONS[101])
    assert m.ok
    assert m.station_id == 101
    assert m.station_name == "Test Fjord"
    assert m.updated == datetime(2026, 12, 18, 9, 15, tzinfo=UTC)
    assert (m.wind_speed, m.wind_gust, m.wind_speed_min) == (5.4, 8.1, 3.2)
    assert m.wind_direction == 225
    assert m.temperature == -4.3
    assert m.humidity == 81.5
    assert m.pressure == 1002
    assert m.rain == 0.1
    assert m.battery == 4.12
    assert (m.daily_max_temperature, m.daily_min_temperature, m.daily_rain) == (
        -2.5,
        -8.1,
        0.4,
    )
    assert (m.latitude, m.longitude, m.altitude) == (60.1, 10.2, 30)


def test_parse_public_measurement_converts_kmh() -> None:
    """Public data comes in km/h and is converted to m/s."""
    m = parse_measurement(PUBLIC_STATIONS[201], default_wind_unit="km/h")
    assert (m.wind_speed, m.wind_gust, m.wind_speed_min) == (10.0, 15.0, 5.0)
    assert m.updated == datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
    assert m.altitude == 750
    assert m.humidity is None


@pytest.mark.parametrize(
    ("unit", "expected"), [("knots", 5.14), ("mph", 4.47), ("km/h", 2.78), ("m/s", 10)]
)
def test_parse_wind_units(unit: str, expected: float) -> None:
    """The wind unit in the record wins over the default."""
    m = parse_measurement({"stationId": 1, "wind": {"speed": 10, "unit": unit}})
    assert m.wind_speed == expected


def test_parse_error_record() -> None:
    """An error record keeps the message and code."""
    m = parse_measurement(LIVE_STATIONS[103])
    assert not m.ok
    assert m.error_code == "no_data"
    assert m.wind_speed is None

    m = parse_measurement(
        {"stationId": 0, "error": "Wrong station name: 0", "errorCode": None}
    )
    assert not m.ok
    assert m.error_code is None


def test_parse_record_without_station_id() -> None:
    """A record without a station id is rejected."""
    with pytest.raises(HolfuyConnectionError):
        parse_measurement({"wind": {}})


def test_records_envelopes() -> None:
    """Single objects and both list envelopes are understood."""
    assert _records({"stationId": 1}) == [{"stationId": 1}]
    assert _records({"measurements": [{"stationId": 1}]}) == [{"stationId": 1}]
    assert _records({"meta": {}, "data": [{"stationId": 2}]}) == [{"stationId": 2}]
    assert _records([{"stationId": 3}, "junk"]) == [{"stationId": 3}]
    with pytest.raises(HolfuyConnectionError):
        _records({"something": "else"})


async def test_live_is_requested_in_chunks(
    hass: HomeAssistant, holfuy: FakeHolfuy
) -> None:
    """Stations are fetched five per call, with daily values and battery."""
    client = HolfuyClient(async_get_clientsession(hass), API_KEY)
    data = await client.async_get_live([101, 102, 103, 104, 105, 106, 107])

    calls = holfuy.calls_to("/live/")
    assert [url.query["s"] for url in calls] == ["101,102,103,104,105", "106,107"]
    for url in calls:
        assert url.query["pw"] == API_KEY
        assert url.query["su"] == "m/s"
        assert url.query["tu"] == "C"
        assert "daily" in url.query
        assert "batt" in url.query
        assert "utc" in url.query
    assert data[101].ok
    assert data[103].error_code == "no_data"
    assert data[107].error_code == "no_access"


async def test_single_station_reply(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """A one-station reply is not wrapped in a list."""
    client = HolfuyClient(async_get_clientsession(hass), API_KEY)
    data = await client.async_get_live([101])
    assert list(data) == [101]


async def test_accessible_stations(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """The stations a key can read are listed."""
    client = HolfuyClient(async_get_clientsession(hass), API_KEY)
    stations = await client.async_get_accessible_stations()
    assert sorted(stations) == [101, 102, 103]
    assert holfuy.calls_to("/live/")[0].query["s"] == "all"


async def test_rejected_key(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """A rejected key gets a plain "No access" text."""
    client = HolfuyClient(async_get_clientsession(hass), "wrong")
    with pytest.raises(HolfuyAuthError):
        await client.async_get_accessible_stations()


async def test_live_without_key(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """The live API cannot be used without a key."""
    client = HolfuyClient(async_get_clientsession(hass))
    assert not client.has_api_key
    with pytest.raises(HolfuyAuthError):
        await client.async_get_live([101])
    assert holfuy.calls == []


async def test_public(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """Public data is fetched without a key and converted to m/s."""
    client = HolfuyClient(async_get_clientsession(hass))
    data = await client.async_get_public([201, 202])
    url = holfuy.calls_to("/")[0]
    assert url.query["s"] == "201,202"
    assert "info" in url.query
    assert "pw" not in url.query
    assert data[201].wind_speed == 10.0
    assert data[202].error_code == "api_disabled"


async def test_station_list(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """The public station list is parsed."""
    client = HolfuyClient(async_get_clientsession(hass))
    stations = await client.async_get_station_list()
    assert stations[201].name == "Public Hill"
    assert stations[201].country == "Hungary"
    assert stations[202].latitude is None


@pytest.mark.parametrize(
    "exc", [TimeoutError(), aiohttp.ClientConnectionError(f"failed for pw={API_KEY}")]
)
async def test_connection_errors(
    hass: HomeAssistant, holfuy: FakeHolfuy, exc: Exception
) -> None:
    """Network errors become HolfuyConnectionError without the key in them."""
    holfuy.exc = exc
    client = HolfuyClient(async_get_clientsession(hass), API_KEY)
    with pytest.raises(HolfuyConnectionError) as err:
        await client.async_get_live([101])
    assert API_KEY not in str(err.value)


@pytest.mark.parametrize(
    ("status", "error"), [(500, HolfuyConnectionError), (403, HolfuyAuthError)]
)
async def test_http_error(
    hass: HomeAssistant, holfuy: FakeHolfuy, status: int, error: type[Exception]
) -> None:
    """HTTP errors are mapped to the client's errors."""
    holfuy.status = status
    client = HolfuyClient(async_get_clientsession(hass))
    with pytest.raises(error):
        await client.async_get_station_list()


async def test_bad_station_list(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """A station list in an unknown shape is an error."""
    holfuy.station_list = None  # type: ignore[assignment]
    client = HolfuyClient(async_get_clientsession(hass))
    with pytest.raises(HolfuyConnectionError):
        await client.async_get_station_list()


async def test_unexpected_text(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """A text answer other than "No access" is a connection error."""
    holfuy.text = "Too many requests"
    client = HolfuyClient(async_get_clientsession(hass))
    with pytest.raises(HolfuyConnectionError):
        await client.async_get_public([201])
