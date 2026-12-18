"""Data update coordinator for the Holfuy integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ERROR_NO_ACCESS,
    HolfuyAuthError,
    HolfuyClient,
    HolfuyError,
    HolfuyMeasurement,
)
from .const import (
    CONF_SOURCE,
    CONF_STATION_ID,
    DEFAULT_SCAN_INTERVAL_LIVE,
    DEFAULT_SCAN_INTERVAL_PUBLIC,
    DOMAIN,
    LOGGER,
    MIN_SCAN_INTERVAL,
    SOURCE_LIVE,
    SOURCE_PUBLIC,
    SUBENTRY_TYPE_STATION,
)

type HolfuyConfigEntry = ConfigEntry[HolfuyCoordinator]


def get_scan_interval(entry: ConfigEntry) -> timedelta:
    """Return the polling interval for an entry."""
    if (seconds := entry.options.get(CONF_SCAN_INTERVAL)) is not None:
        return max(timedelta(seconds=seconds), MIN_SCAN_INTERVAL)
    if entry.data.get(CONF_API_KEY):
        return DEFAULT_SCAN_INTERVAL_LIVE
    return DEFAULT_SCAN_INTERVAL_PUBLIC


def get_stations(entry: ConfigEntry) -> dict[int, str]:
    """Return the entry's stations as {station id: source}."""
    return {
        subentry.data[CONF_STATION_ID]: subentry.data.get(CONF_SOURCE, SOURCE_PUBLIC)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_STATION
    }


class HolfuyCoordinator(DataUpdateCoordinator[dict[int, HolfuyMeasurement]]):
    """Fetches the newest readings of all stations of one config entry."""

    config_entry: HolfuyConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HolfuyConfigEntry, client: HolfuyClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=get_scan_interval(entry),
            always_update=False,
        )
        self.client = client
        self._station_errors: dict[int, str] = {}

    async def _async_update_data(self) -> dict[int, HolfuyMeasurement]:
        """Fetch data from Holfuy."""
        stations = get_stations(self.config_entry)
        live = [sid for sid, source in stations.items() if source == SOURCE_LIVE]
        public = [sid for sid, source in stations.items() if source != SOURCE_LIVE]

        data: dict[int, HolfuyMeasurement] = {}
        try:
            if live:
                data |= await self.client.async_get_live(live)
            if public:
                data |= await self.client.async_get_public(public)
        except HolfuyAuthError as err:
            if not self.client.has_api_key:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except HolfuyError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        # A revoked key does not fail the request: every station just
        # answers "no access".
        if live and all(
            (m := data.get(sid)) is not None and m.error_code == ERROR_NO_ACCESS
            for sid in live
        ):
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            )

        self._log_station_errors(stations, data)
        return data

    def _log_station_errors(
        self, stations: dict[int, str], data: dict[int, HolfuyMeasurement]
    ) -> None:
        """Log when a station stops or starts sending data, not on every poll."""
        for station_id in stations:
            measurement = data.get(station_id)
            error = (
                "no reading in the response"
                if measurement is None
                else measurement.error
            )
            previous = self._station_errors.get(station_id)
            if error and error != previous:
                LOGGER.info("Holfuy station %s has no data: %s", station_id, error)
            elif not error and previous:
                LOGGER.info("Holfuy station %s is sending data again", station_id)
            if error:
                self._station_errors[station_id] = error
            else:
                self._station_errors.pop(station_id, None)
