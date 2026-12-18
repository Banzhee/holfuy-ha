"""Config flow for the Holfuy integration."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    ERROR_API_DISABLED,
    ERROR_NO_DATA,
    HolfuyAuthError,
    HolfuyClient,
    HolfuyError,
    HolfuyMeasurement,
    HolfuyStationInfo,
)
from .const import (
    CONF_SOURCE,
    CONF_STATION_ID,
    CONF_STATIONS,
    DOMAIN,
    LOGGER,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SOURCE_LIVE,
    SOURCE_PUBLIC,
    SUBENTRY_TYPE_STATION,
)
from .coordinator import get_scan_interval, get_stations

API_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
STATION_TEXT_SELECTOR = TextSelector()

# Station IDs may be typed as numbers or pasted as holfuy.com addresses,
# like https://holfuy.com/en/weather/1033.
_SEPARATORS = re.compile(r"[\s,;]+")
_STATION_URL = re.compile(r"holfuy\.com/.*?/(?:weather|data)/(\d+)", re.IGNORECASE)


class StationError(Exception):
    """A station cannot be added."""

    def __init__(self, error: str, station_id: int | str) -> None:
        """Initialize the error with a translation key and the station."""
        super().__init__(error)
        self.error = error
        self.station_id = str(station_id)


@dataclass(frozen=True, slots=True)
class ValidatedStation:
    """A station that passed validation."""

    station_id: int
    title: str
    source: str

    def as_subentry(self) -> ConfigSubentryData:
        """Return the station as subentry data."""
        return ConfigSubentryData(
            subentry_type=SUBENTRY_TYPE_STATION,
            title=self.title,
            unique_id=str(self.station_id),
            data={CONF_STATION_ID: self.station_id, CONF_SOURCE: self.source},
        )


def parse_station_ids(value: str | Iterable[str] | None) -> list[int]:
    """Parse station IDs from text or a list of texts.

    Raises StationError("invalid_station_id") for anything that is not an ID.
    """
    if value is None:
        return []
    items = [value] if isinstance(value, str) else list(value)
    station_ids: list[int] = []
    for item in items:
        item = str(item).strip()
        if match := _STATION_URL.search(item):
            parts = [match.group(1)]
        else:
            parts = [part for part in _SEPARATORS.split(item) if part]
        for part in parts:
            if not part.isdigit() or int(part) <= 0:
                raise StationError("invalid_station_id", part)
            if (station_id := int(part)) not in station_ids:
                station_ids.append(station_id)
    return station_ids


def configured_station_ids(hass: HomeAssistant) -> set[int]:
    """Return the stations set up in any Holfuy entry."""
    return {
        station_id
        for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False)
        for station_id in get_stations(entry)
    }


async def async_validate_stations(
    client: HolfuyClient, station_ids: list[int]
) -> list[ValidatedStation]:
    """Check that the stations can be read, and find their names.

    Stations are read from the live API when the key has access to them, and
    from the free public API otherwise. Raises StationError for the first
    station that cannot be read, and HolfuyError if Holfuy cannot be reached.
    """
    live: dict[int, HolfuyMeasurement] = {}
    if client.has_api_key:
        live = await client.async_get_live(station_ids)

    station_list: dict[int, HolfuyStationInfo] | None = None

    async def public_info(station_id: int) -> HolfuyStationInfo | None:
        nonlocal station_list
        if station_list is None:
            station_list = await client.async_get_station_list()
        return station_list.get(station_id)

    validated: dict[int, ValidatedStation] = {}
    public_ids: list[int] = []
    for station_id in station_ids:
        measurement = live.get(station_id)
        if measurement is not None and measurement.ok:
            name = measurement.station_name or f"Holfuy {station_id}"
            validated[station_id] = ValidatedStation(station_id, name, SOURCE_LIVE)
            continue
        if measurement is not None and measurement.error_code == ERROR_NO_DATA:
            # The key works for this station, it is just quiet right now.
            info = await public_info(station_id)
            name = info.name if info else f"Holfuy {station_id}"
            validated[station_id] = ValidatedStation(station_id, name, SOURCE_LIVE)
            continue
        if measurement is not None and measurement.error_code == ERROR_API_DISABLED:
            raise StationError("station_api_disabled", station_id)
        if (info := await public_info(station_id)) is None:
            raise StationError(
                "station_no_access" if client.has_api_key else "station_not_found",
                station_id,
            )
        validated[station_id] = ValidatedStation(station_id, info.name, SOURCE_PUBLIC)
        public_ids.append(station_id)

    if public_ids:
        for station_id, measurement in (
            await client.async_get_public(public_ids)
        ).items():
            if measurement.error_code == ERROR_API_DISABLED:
                raise StationError("station_api_disabled", station_id)

    return [validated[station_id] for station_id in station_ids]


def _station_options(
    stations: Mapping[int, HolfuyMeasurement], exclude: set[int]
) -> list[SelectOptionDict]:
    """Return select options for stations the API key has access to."""
    return [
        SelectOptionDict(
            value=str(station_id),
            label=f"{measurement.station_name or 'Holfuy'} ({station_id})",
        )
        for station_id, measurement in sorted(stations.items())
        if station_id not in exclude
    ]


class HolfuyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Holfuy."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._api_key: str | None = None
        self._accessible: dict[int, HolfuyMeasurement] = {}

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the subentry types this integration supports."""
        return {SUBENTRY_TYPE_STATION: StationSubentryFlowHandler}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return HolfuyOptionsFlow()

    def _key_in_use(
        self, api_key: str | None, ignore: ConfigEntry | None = None
    ) -> bool:
        """Return True if another entry already uses this key (or no key)."""
        return any(
            (entry.data.get(CONF_API_KEY) or None) == api_key
            for entry in self._async_current_entries(include_ignore=False)
            if entry is not ignore
        )

    async def _async_check_key(self, api_key: str) -> dict[str, str]:
        """Validate an API key and remember the stations it gives access to."""
        client = HolfuyClient(async_get_clientsession(self.hass), api_key)
        try:
            self._accessible = await client.async_get_accessible_stations()
        except HolfuyAuthError:
            return {"base": "invalid_auth"}
        except HolfuyError:
            return {"base": "cannot_connect"}
        except Exception:
            LOGGER.exception("Unexpected error while checking the Holfuy API key")
            return {"base": "unknown"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API key. Without one, only public stations work."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = (user_input.get(CONF_API_KEY) or "").strip() or None
            if self._key_in_use(api_key):
                return self.async_abort(
                    reason="already_configured"
                    if api_key
                    else "public_already_configured"
                )
            if api_key:
                errors = await self._async_check_key(api_key)
            if not errors:
                self._api_key = api_key
                return await self.async_step_stations()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(CONF_API_KEY): API_KEY_SELECTOR}), user_input
            ),
            errors=errors,
        )

    async def async_step_stations(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the stations to monitor."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"station_id": ""}
        if user_input is not None:
            client = HolfuyClient(async_get_clientsession(self.hass), self._api_key)
            try:
                station_ids = parse_station_ids(user_input.get(CONF_STATIONS))
                if not station_ids:
                    raise StationError("no_stations", "")
                configured = configured_station_ids(self.hass)
                for station_id in station_ids:
                    if station_id in configured:
                        raise StationError("station_already_configured", station_id)
                stations = await async_validate_stations(client, station_ids)
            except StationError as err:
                errors[CONF_STATIONS] = err.error
                placeholders["station_id"] = err.station_id
            except HolfuyAuthError:
                errors["base"] = "invalid_auth"
            except HolfuyError:
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected error while checking Holfuy stations")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title="Holfuy" if self._api_key else "Holfuy public stations",
                    data={CONF_API_KEY: self._api_key} if self._api_key else {},
                    subentries=[station.as_subentry() for station in stations],
                )

        if self._accessible:
            configured = configured_station_ids(self.hass)
            options = _station_options(self._accessible, configured)
            schema = vol.Schema(
                {
                    vol.Required(
                        CONF_STATIONS, default=[option["value"] for option in options]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            multiple=True,
                            custom_value=True,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            )
        else:
            schema = vol.Schema({vol.Required(CONF_STATIONS): STATION_TEXT_SELECTOR})

        return self.async_show_form(
            step_id="stations",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected API key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API key."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            if self._key_in_use(api_key, ignore=entry):
                errors["base"] = "key_in_use"
            else:
                errors = await self._async_check_key(api_key)
            if not errors:
                # The update listener reloads the entry when the key changes.
                if entry.data.get(CONF_API_KEY) == api_key:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_update_and_abort(
                    entry, data_updates={CONF_API_KEY: api_key}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): API_KEY_SELECTOR}),
            errors=errors,
            description_placeholders={"title": entry.title},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add, change or remove the API key."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            api_key = (user_input.get(CONF_API_KEY) or "").strip() or None
            uses_live = SOURCE_LIVE in get_stations(entry).values()
            if self._key_in_use(api_key, ignore=entry):
                errors["base"] = "key_in_use" if api_key else "public_in_use"
            elif api_key is None and uses_live:
                errors["base"] = "api_key_required"
            elif api_key is not None:
                errors = await self._async_check_key(api_key)
            if not errors:
                # The update listener reloads the entry after these changes.
                self._move_stations_to_live(entry)
                if (entry.data.get(CONF_API_KEY) or None) == api_key:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_update_and_abort(
                    entry,
                    data={CONF_API_KEY: api_key} if api_key else {},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(CONF_API_KEY): API_KEY_SELECTOR}),
                user_input or {CONF_API_KEY: entry.data.get(CONF_API_KEY, "")},
            ),
            errors=errors,
        )

    @callback
    def _move_stations_to_live(self, entry: ConfigEntry) -> None:
        """Read public stations from the live API once the key covers them."""
        for subentry in entry.subentries.values():
            if (
                subentry.subentry_type == SUBENTRY_TYPE_STATION
                and subentry.data.get(CONF_SOURCE) != SOURCE_LIVE
                and subentry.data[CONF_STATION_ID] in self._accessible
            ):
                self.hass.config_entries.async_update_subentry(
                    entry, subentry, data={**subentry.data, CONF_SOURCE: SOURCE_LIVE}
                )


class StationSubentryFlowHandler(ConfigSubentryFlow):
    """Add a station to a Holfuy entry."""

    def __init__(self) -> None:
        """Initialize the flow."""
        self._accessible: dict[int, HolfuyMeasurement] | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for the station."""
        entry = self._get_entry()
        client = HolfuyClient(
            async_get_clientsession(self.hass), entry.data.get(CONF_API_KEY)
        )
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"station_id": ""}

        if user_input is not None:
            try:
                station_ids = parse_station_ids(user_input.get(CONF_STATION_ID))
                if len(station_ids) != 1:
                    raise StationError("one_station", "")
                if station_ids[0] in configured_station_ids(self.hass):
                    raise StationError("station_already_configured", station_ids[0])
                (station,) = await async_validate_stations(client, station_ids)
            except StationError as err:
                errors[CONF_STATION_ID] = err.error
                placeholders["station_id"] = err.station_id
            except HolfuyAuthError:
                errors["base"] = "invalid_auth"
            except HolfuyError:
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected error while checking a Holfuy station")
                errors["base"] = "unknown"
            else:
                subentry = station.as_subentry()
                return self.async_create_entry(
                    title=subentry["title"],
                    data=subentry["data"],
                    unique_id=subentry["unique_id"],
                )

        if client.has_api_key and self._accessible is None:
            try:
                self._accessible = await client.async_get_accessible_stations()
            except HolfuyError:
                self._accessible = {}

        options = _station_options(
            self._accessible or {}, configured_station_ids(self.hass)
        )
        selector: SelectSelector | TextSelector = STATION_TEXT_SELECTOR
        if options:
            selector = SelectSelector(
                SelectSelectorConfig(
                    options=options,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_STATION_ID): selector}), user_input
            ),
            errors=errors,
            description_placeholders=placeholders,
        )


class HolfuyOptionsFlow(OptionsFlow):
    """Change how often Holfuy is polled."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )

        current = int(get_scan_interval(self.config_entry).total_seconds())
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL.total_seconds(),
                            max=MAX_SCAN_INTERVAL.total_seconds(),
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    )
                }
            ),
        )
