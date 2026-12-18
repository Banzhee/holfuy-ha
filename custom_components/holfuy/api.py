"""Async client for the Holfuy weather station API.

Holfuy has two read APIs:

* The live API (``https://api.holfuy.com/live/``) needs an API key (``pw``).
  It serves the newest readings of the stations the key has access to.
* The public API (``https://api.holfuy.com/``) needs no key. It serves
  averaged data for public stations, at most five stations per call.

Both are normalised into ``HolfuyMeasurement`` with wind speeds in m/s and
temperatures in °C.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import logging
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

LIVE_URL = "https://api.holfuy.com/live/"
PUBLIC_URL = "https://api.holfuy.com/"
STATIONS_URL = "https://api.holfuy.com/stations/stations.json"

# The public API takes at most 5 stations per call, and the live API returns
# daily values for at most 5 stations per call.
MAX_STATIONS_PER_CALL = 5
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)

ERROR_NO_ACCESS = "no_access"
ERROR_NO_DATA = "no_data"
ERROR_API_DISABLED = "api_disabled"

_WIND_UNIT_TO_MS: dict[str, float] = {
    "m/s": 1.0,
    "km/h": 1 / 3.6,
    "kmh": 1 / 3.6,
    "knots": 0.514444,
    "knot": 0.514444,
    "kt": 0.514444,
    "kts": 0.514444,
    "mph": 0.44704,
}


class HolfuyError(Exception):
    """Base error for the Holfuy API."""


class HolfuyConnectionError(HolfuyError):
    """The API could not be reached or gave an unexpected answer."""


class HolfuyAuthError(HolfuyError):
    """The API key was rejected."""


@dataclass(frozen=True, slots=True)
class HolfuyStationInfo:
    """A station from Holfuy's public station list."""

    station_id: int
    name: str
    latitude: float | None = None
    longitude: float | None = None
    altitude: float | None = None
    country: str | None = None
    station_type: str | None = None


@dataclass(frozen=True, slots=True)
class HolfuyMeasurement:
    """The newest reading of one station, in m/s, °C, %, hPa and mm."""

    station_id: int
    station_name: str | None = None
    updated: datetime | None = None
    wind_speed: float | None = None
    wind_gust: float | None = None
    wind_speed_min: float | None = None
    wind_direction: float | None = None
    temperature: float | None = None
    humidity: float | None = None
    pressure: float | None = None
    rain: float | None = None
    battery: float | None = None
    daily_max_temperature: float | None = None
    daily_min_temperature: float | None = None
    daily_rain: float | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude: float | None = None
    error: str | None = None
    error_code: str | None = None

    @property
    def ok(self) -> bool:
        """Return True if the station sent data."""
        return self.error is None and self.error_code is None


def _float(value: Any) -> float | None:
    """Return value as a float, or None if it is missing or not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _datetime(value: Any) -> datetime | None:
    """Parse a Holfuy timestamp. Naive timestamps are UTC (we ask for UTC)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_measurement(
    raw: Mapping[str, Any], default_wind_unit: str = "m/s"
) -> HolfuyMeasurement:
    """Turn one station record from either API into a HolfuyMeasurement."""
    try:
        station_id = int(raw["stationId"])
    except (KeyError, TypeError, ValueError) as err:
        raise HolfuyConnectionError("Station record without a station id") from err

    if raw.get("error") or raw.get("errorCode"):
        return HolfuyMeasurement(
            station_id=station_id,
            error=str(raw.get("error") or raw.get("errorCode")),
            error_code=raw.get("errorCode") or None,
        )

    wind: Mapping[str, Any] = raw.get("wind") or {}
    unit = str(wind.get("unit") or default_wind_unit).strip().lower()
    if (factor := _WIND_UNIT_TO_MS.get(unit)) is None:
        _LOGGER.warning("Unknown wind speed unit %r, treating it as m/s", unit)
        factor = 1.0

    def wind_ms(*keys: str) -> float | None:
        for key in keys:
            if (value := _float(wind.get(key))) is not None:
                return round(value * factor, 2)
        return None

    daily: Mapping[str, Any] = raw.get("daily") or {}
    location: Mapping[str, Any] = raw.get("location") or {}
    humidity = raw.get("humidity", raw.get("rh"))
    daily_rain = daily.get("sum_rain", daily.get("rain"))
    altitude = raw.get("altitude", location.get("altitude"))

    return HolfuyMeasurement(
        station_id=station_id,
        station_name=raw.get("stationName") or None,
        updated=_datetime(raw.get("dateTime")),
        wind_speed=wind_ms("speed"),
        wind_gust=wind_ms("gust"),
        wind_speed_min=wind_ms("min", "speedMin"),
        wind_direction=_float(wind.get("direction")),
        temperature=_float(raw.get("temperature")),
        humidity=_float(humidity),
        pressure=_float(raw.get("pressure")),
        rain=_float(raw.get("rain")),
        battery=_float(raw.get("battery")),
        daily_max_temperature=_float(daily.get("max_temp")),
        daily_min_temperature=_float(daily.get("min_temp")),
        daily_rain=_float(daily_rain),
        latitude=_float(location.get("latitude")),
        longitude=_float(location.get("longitude")),
        altitude=_float(altitude),
    )


def _records(payload: Any) -> list[Mapping[str, Any]]:
    """Return the station records of a response.

    A single station comes back as one object; several come back wrapped in
    "measurements" (live API) or "data" (public API).
    """
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, Mapping)]
    if isinstance(payload, Mapping):
        for key in ("measurements", "data"):
            if isinstance(records := payload.get(key), list):
                return [r for r in records if isinstance(r, Mapping)]
        if "stationId" in payload:
            return [payload]
    raise HolfuyConnectionError("Unexpected response from Holfuy")


def _chunks(items: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


class HolfuyClient:
    """Client for the Holfuy APIs."""

    def __init__(
        self, session: aiohttp.ClientSession, api_key: str | None = None
    ) -> None:
        """Initialize the client. Without an API key only public data works."""
        self._session = session
        self._api_key = api_key or None

    @property
    def has_api_key(self) -> bool:
        """Return True if the client has an API key."""
        return self._api_key is not None

    async def _request(self, url: str, params: Mapping[str, str] | None) -> Any:
        """Do a GET request and return the decoded JSON."""
        try:
            async with self._session.get(
                url, params=params, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status in (401, 403):
                    raise HolfuyAuthError(f"Holfuy refused access (HTTP {resp.status})")
                if resp.status >= 400:
                    raise HolfuyConnectionError(f"Holfuy answered HTTP {resp.status}")
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            message = str(err) or type(err).__name__
            if self._api_key:
                message = message.replace(self._api_key, "***")
            raise HolfuyConnectionError(f"Error talking to Holfuy: {message}") from err

        try:
            return json.loads(text)
        except ValueError:
            message = text.strip()
            # A rejected key gets HTTP 200 and the plain text "No access".
            if "no access" in message.lower():
                raise HolfuyAuthError("Holfuy rejected the API key") from None
            raise HolfuyConnectionError(
                f"Unexpected response from Holfuy: {message[:100]!r}"
            ) from None

    def _live_params(self, stations: str) -> dict[str, str]:
        if self._api_key is None:
            raise HolfuyAuthError("The live API needs an API key")
        return {
            "s": stations,
            "pw": self._api_key,
            "m": "JSON",
            "tu": "C",
            "su": "m/s",
            "utc": "True",
            "loc": "True",
        }

    async def async_get_live(
        self, station_ids: Iterable[int]
    ) -> dict[int, HolfuyMeasurement]:
        """Get the newest readings for stations from the keyed live API."""
        results: dict[int, HolfuyMeasurement] = {}
        for chunk in _chunks(sorted(set(station_ids)), MAX_STATIONS_PER_CALL):
            params = self._live_params(",".join(map(str, chunk)))
            params |= {"daily": "True", "batt": "True"}
            for record in _records(await self._request(LIVE_URL, params)):
                measurement = parse_measurement(record)
                results[measurement.station_id] = measurement
        return results

    async def async_get_accessible_stations(self) -> dict[int, HolfuyMeasurement]:
        """Get the stations the API key has access to.

        Raises HolfuyAuthError if the key is rejected.
        """
        payload = await self._request(LIVE_URL, self._live_params("all"))
        stations: dict[int, HolfuyMeasurement] = {}
        for record in _records(payload):
            measurement = parse_measurement(record)
            if measurement.error_code != ERROR_NO_ACCESS:
                stations[measurement.station_id] = measurement
        return stations

    async def async_get_public(
        self, station_ids: Iterable[int]
    ) -> dict[int, HolfuyMeasurement]:
        """Get averaged readings for public stations from the free API."""
        results: dict[int, HolfuyMeasurement] = {}
        for chunk in _chunks(sorted(set(station_ids)), MAX_STATIONS_PER_CALL):
            payload = await self._request(
                PUBLIC_URL, {"s": ",".join(map(str, chunk)), "info": ""}
            )
            wind_unit = "km/h"
            if isinstance(payload, Mapping):
                units = payload.get("units") or {}
                wind_unit = (units.get("wind") or {}).get("speed") or wind_unit
            for record in _records(payload):
                measurement = parse_measurement(record, default_wind_unit=wind_unit)
                results[measurement.station_id] = measurement
        return results

    async def async_get_station_list(self) -> dict[int, HolfuyStationInfo]:
        """Get Holfuy's list of public stations."""
        payload = await self._request(STATIONS_URL, None)
        records = (
            payload.get("holfuyStationsList") if isinstance(payload, Mapping) else None
        )
        if not isinstance(records, list):
            raise HolfuyConnectionError("Unexpected station list from Holfuy")
        stations: dict[int, HolfuyStationInfo] = {}
        for record in records:
            try:
                station_id = int(record["id"])
            except (KeyError, TypeError, ValueError):
                continue
            location = record.get("location") or {}
            stations[station_id] = HolfuyStationInfo(
                station_id=station_id,
                name=str(record.get("name") or station_id),
                latitude=_float(location.get("latitude")),
                longitude=_float(location.get("longitude")),
                altitude=_float(location.get("altitude")),
                country=location.get("countryName"),
                station_type=record.get("type"),
            )
        return stations
