"""Fixtures for the Holfuy tests."""

from __future__ import annotations

from collections.abc import Generator
import copy
import re
from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_API_KEY
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.holfuy.const import (
    CONF_SOURCE,
    CONF_STATION_ID,
    DOMAIN,
    SOURCE_LIVE,
    SOURCE_PUBLIC,
    SUBENTRY_TYPE_STATION,
)

pytest_plugins = "pytest_homeassistant_custom_component"

API_KEY = "test-api-key"

# Readings as the keyed live API returns them (asked for m/s, °C and UTC).
LIVE_STATIONS: dict[int, dict[str, Any]] = {
    101: {
        "stationId": 101,
        "stationName": "Test Fjord",
        "location": {"latitude": "60.1", "longitude": "10.2", "altitude": 30},
        "dateTime": "2026-12-18 09:15:00",
        "wind": {
            "speed": 5.4,
            "gust": 8.1,
            "min": 3.2,
            "unit": "m/s",
            "direction": 225,
        },
        "battery": 4.12,
        "daily": {"max_temp": -2.5, "min_temp": -8.1, "sum_rain": 0.4},
        "temperature": -4.3,
        "humidity": 81.5,
        "pressure": 1002,
        "rain": 0.1,
    },
    102: {
        "stationId": 102,
        "stationName": "Test Ridge",
        "location": {"latitude": "60.3", "longitude": "10.4", "altitude": 420},
        "dateTime": "2026-12-18 09:15:00",
        "wind": {
            "speed": 12,
            "gust": 15.5,
            "min": 9.8,
            "unit": "m/s",
            "direction": 350,
        },
        "battery": 4.05,
        "daily": {"max_temp": 1.0, "min_temp": -3.0},
        "temperature": -1.2,
    },
    103: {
        "stationId": 103,
        "error": "No new data in the last 10 minutes from this station.",
        "errorCode": "no_data",
    },
}

# Readings as the free public API returns them (km/h).
PUBLIC_STATIONS: dict[int, dict[str, Any]] = {
    201: {
        "stationId": 201,
        "stationName": "Public Hill",
        "location": {"latitude": 47.1, "longitude": 18.2},
        "altitude": 750,
        "dateTime": "2026-12-18T09:00:00+00:00",
        "wind": {"speed": 36, "gust": 54, "speedMin": 18, "direction": 180},
        "temperature": 3.5,
    },
    202: {
        "stationId": 202,
        "error": "Sorry, but the station's owner has disabled the API access for this station.",
        "errorCode": "api_disabled",
    },
    203: {
        "stationId": 203,
        "error": "No new data in the last 90 minutes from this station.",
        "errorCode": "no_data",
    },
    102: {
        "stationId": 102,
        "stationName": "Test Ridge",
        "location": {"latitude": 60.3, "longitude": 10.4},
        "altitude": 420,
        "dateTime": "2026-12-18T09:00:00+00:00",
        "wind": {"speed": 40, "gust": 50, "speedMin": 30, "direction": 350},
        "temperature": -1.0,
    },
}

STATION_LIST = [
    {"id": 201, "name": "Public Hill", "location": {"latitude": 47.1, "longitude": 18.2, "altitude": 750, "countryCode": "HU", "countryName": "Hungary"}, "type": "Paragliding/HG"},
    {"id": 202, "name": "Closed Point", "location": {"latitude": None, "longitude": None, "altitude": 0, "countryCode": "NO", "countryName": "Norway"}, "type": "Personal Weather station"},
    {"id": 203, "name": "Quiet Bay", "location": {"latitude": 61.0, "longitude": 5.0, "altitude": 5, "countryCode": "NO", "countryName": "Norway"}, "type": "Port/Sailing/Harbor"},
    {"id": 102, "name": "Test Ridge", "location": {"latitude": 60.3, "longitude": 10.4, "altitude": 420, "countryCode": "NO", "countryName": "Norway"}, "type": "Paragliding/HG"},
]  # fmt: skip


class FakeHolfuy:
    """A fake of the Holfuy APIs, served through aioclient_mock."""

    def __init__(self) -> None:
        """Initialize with the default test data."""
        self.api_key = API_KEY
        self.live = copy.deepcopy(LIVE_STATIONS)
        self.public = copy.deepcopy(PUBLIC_STATIONS)
        self.station_list = copy.deepcopy(STATION_LIST)
        self.exc: Exception | None = None
        self.status = 200
        self.text: str | None = None
        self.calls: list[URL] = []

    def calls_to(self, path: str) -> list[URL]:
        """Return the calls made to one endpoint."""
        return [url for url in self.calls if url.path == path]

    async def handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        """Answer a request like Holfuy does."""
        self.calls.append(url)
        if self.exc is not None:
            raise self.exc
        if self.status != 200:
            return AiohttpClientMockResponse(
                method, url, status=self.status, text="Error"
            )
        if self.text is not None:
            return AiohttpClientMockResponse(method, url, text=self.text)
        if url.path == "/stations/stations.json":
            return self._json(method, url, {"holfuyStationsList": self.station_list})

        stations = url.query.get("s", "")
        if url.path == "/live/":
            if url.query.get("pw") != self.api_key:
                if stations == "all":
                    return AiohttpClientMockResponse(method, url, text=" No access")
                records = [
                    {
                        "stationId": int(sid),
                        "error": "Sorry, you don't have access for this station.",
                        "errorCode": "no_access",
                    }
                    for sid in stations.split(",")
                ]
            elif stations == "all":
                records = [r for r in self.live.values()]
            else:
                records = [
                    self.live.get(
                        int(sid),
                        {
                            "stationId": int(sid),
                            "error": "Sorry, you don't have access for this station.",
                            "errorCode": "no_access",
                        },
                    )
                    for sid in stations.split(",")
                ]
            if len(records) == 1:
                return self._json(method, url, records[0])
            return self._json(method, url, {"measurements": records})

        if url.path == "/":
            records = [
                self.public.get(
                    int(sid),
                    {"stationId": int(sid), "error": "no_data", "errorCode": "no_data"},
                )
                for sid in stations.split(",")
            ]
            payload: dict[str, Any] = {
                "meta": {"attribution": "(c) Data: Holfuy (https://holfuy.com/)"},
                "data": records,
            }
            if "info" in url.query:
                payload["units"] = {"wind": {"speed": "km/h", "direction": "degrees"}}
            return self._json(method, url, payload)

        return AiohttpClientMockResponse(method, url, status=404, text="Not found")

    @staticmethod
    def _json(method: str, url: URL, payload: Any) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(method, url, json=payload)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations in all tests."""


@pytest.fixture
def holfuy(aioclient_mock: AiohttpClientMocker) -> FakeHolfuy:
    """Serve the fake Holfuy APIs."""
    fake = FakeHolfuy()
    aioclient_mock.get(
        re.compile(r"^https://api\.holfuy\.com/"), side_effect=fake.handle
    )
    return fake


def station_subentry(station_id: int, title: str, source: str) -> ConfigSubentryData:
    """Return subentry data for a station."""
    return ConfigSubentryData(
        subentry_type=SUBENTRY_TYPE_STATION,
        title=title,
        unique_id=str(station_id),
        data={CONF_STATION_ID: station_id, CONF_SOURCE: source},
    )


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return an entry with a key, two live stations and one public one."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Holfuy",
        data={CONF_API_KEY: API_KEY},
        subentries_data=[
            station_subentry(101, "Test Fjord", SOURCE_LIVE),
            station_subentry(103, "Quiet Station", SOURCE_LIVE),
            station_subentry(201, "Public Hill", SOURCE_PUBLIC),
        ],
    )


@pytest.fixture
def public_config_entry() -> MockConfigEntry:
    """Return an entry without a key."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Holfuy public stations",
        data={},
        subentries_data=[station_subentry(201, "Public Hill", SOURCE_PUBLIC)],
    )


@pytest.fixture
def no_setup() -> Generator[None]:
    """Keep config flows from setting up the entry they create."""
    with patch("custom_components.holfuy.async_setup_entry", return_value=True):
        yield
