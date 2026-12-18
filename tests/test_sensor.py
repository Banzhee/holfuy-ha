"""Tests for Holfuy setup and sensors."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_SCAN_INTERVAL, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.holfuy.const import DOMAIN, SOURCE_LIVE, SUBENTRY_TYPE_STATION
from custom_components.holfuy.diagnostics import async_get_config_entry_diagnostics
from custom_components.holfuy.sensor import cardinal_direction

from .conftest import FakeHolfuy


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("degrees", "expected"),
    [
        (None, None),
        (0, "n"),
        (11.2, "n"),
        (11.3, "nne"),
        (225, "sw"),
        (350, "n"),
        (360, "n"),
        (-90, "w"),
    ],
)
def test_cardinal_direction(degrees: float | None, expected: str | None) -> None:
    """Bearings map to 16 compass points."""
    assert cardinal_direction(degrees) == expected


async def test_sensors(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Every station gets a device with the sensors it reports."""
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    expected = {
        "sensor.test_fjord_wind_speed": ("19.44", "km/h"),
        "sensor.test_fjord_wind_gust": ("29.16", "km/h"),
        "sensor.test_fjord_wind_direction": ("225.0", "°"),
        "sensor.test_fjord_wind_direction_compass": ("sw", None),
        "sensor.test_fjord_temperature": ("-4.3", "°C"),
        "sensor.test_fjord_humidity": ("81.5", "%"),
        "sensor.test_fjord_atmospheric_pressure": ("1002.0", "hPa"),
        "sensor.test_fjord_rain": ("0.1", "mm"),
        "sensor.test_fjord_today_s_maximum_temperature": ("-2.5", "°C"),
        "sensor.test_fjord_today_s_minimum_temperature": ("-8.1", "°C"),
        "sensor.test_fjord_rain_today": ("0.4", "mm"),
        "sensor.test_fjord_battery_voltage": ("4.12", "V"),
        "sensor.test_fjord_last_reading": ("2026-12-18T09:15:00+00:00", None),
        # Public data arrives in km/h. It is stored as m/s, and HA shows
        # wind speeds in km/h for metric systems.
        "sensor.public_hill_wind_speed": ("36.0", "km/h"),
        "sensor.public_hill_wind_gust": ("54.0", "km/h"),
        "sensor.public_hill_temperature": ("3.5", "°C"),
    }
    for entity_id, (value, unit) in expected.items():
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.state == value, entity_id
        assert state.attributes.get("unit_of_measurement") == unit, entity_id
        assert state.attributes["attribution"] == "Data provided by Holfuy"

    # The minimum wind speed sensor exists but is disabled by default.
    reg = entity_registry.async_get("sensor.test_fjord_minimum_wind_speed")
    assert reg is not None
    assert reg.disabled_by is er.RegistryEntryDisabler.INTEGRATION

    # Sensors a station does not report are not created.
    assert hass.states.get("sensor.public_hill_humidity") is None
    assert hass.states.get("sensor.public_hill_battery_voltage") is None

    # A quiet station gets its wind sensors, unavailable until it reports.
    assert hass.states.get("sensor.quiet_station_wind_speed").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.quiet_station_temperature") is None

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, "101"), config_entry.entry_id
    )
    assert device is not None
    assert device.name == "Test Fjord"
    assert device.manufacturer == "Holfuy"
    assert device.configuration_url == "https://holfuy.com/en/weather/101"
    subentry_id = next(
        sid for sid, sub in config_entry.subentries.items() if sub.unique_id == "101"
    )
    assert device.config_entry_id == config_entry.entry_id
    assert device.config_subentry_id == subentry_id


async def test_new_sensors_and_recovery(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A quiet station comes back, and new readings add sensors."""
    await _setup(hass, config_entry)
    assert hass.states.get("sensor.quiet_station_humidity") is None

    holfuy.live[103] = {
        "stationId": 103,
        "stationName": "Quiet Station",
        "dateTime": "2026-12-18 09:30:00",
        "wind": {"speed": 2, "gust": 3, "min": 1, "unit": "m/s", "direction": 90},
        "humidity": 60,
    }
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.quiet_station_wind_speed").state == "7.2"
    assert hass.states.get("sensor.quiet_station_wind_direction_compass").state == "e"
    assert hass.states.get("sensor.quiet_station_humidity").state == "60.0"


async def test_station_goes_quiet(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A station that stops reporting becomes unavailable, others stay."""
    await _setup(hass, config_entry)
    holfuy.live[101] = {
        "stationId": 101,
        "error": "No new data",
        "errorCode": "no_data",
    }
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.test_fjord_wind_speed").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.test_fjord_humidity").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.public_hill_wind_speed").state == "36.0"


async def test_entities_kept_while_quiet_after_restart(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
) -> None:
    """Sensors known from earlier runs are created even if the station is quiet."""
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)

    holfuy.live[101] = {
        "stationId": 101,
        "error": "No new data",
        "errorCode": "no_data",
    }
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.test_fjord_humidity").state == STATE_UNAVAILABLE


async def test_setup_retry_on_connection_error(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """Setup is retried when Holfuy can't be reached."""
    holfuy.exc = TimeoutError()
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_revoked_key_starts_reauth(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """When every keyed station says "no access", the user is asked for a key."""
    await _setup(hass, config_entry)
    holfuy.api_key = "another-key"
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_public_entry_never_reauths(
    hass: HomeAssistant, holfuy: FakeHolfuy, public_config_entry: MockConfigEntry
) -> None:
    """An entry without a key uses the public API and a 5 minute interval."""
    await _setup(hass, public_config_entry)
    assert public_config_entry.state is ConfigEntryState.LOADED
    assert public_config_entry.runtime_data.update_interval == timedelta(minutes=5)
    assert not holfuy.calls_to("/live/")

    holfuy.status = 403
    await public_config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert hass.states.get("sensor.public_hill_wind_speed").state == STATE_UNAVAILABLE


async def test_options_change_interval(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """Changing the interval reloads the entry with it."""
    await _setup(hass, config_entry)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_SCAN_INTERVAL: 120}
    )
    await hass.async_block_till_done()
    assert config_entry.runtime_data.update_interval == timedelta(minutes=2)


async def test_add_and_remove_station(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Adding a station creates its sensors, removing it removes its device."""
    await _setup(hass, config_entry)

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_TYPE_STATION),
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"station_id": "102"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("sensor.test_ridge_wind_speed").state == "43.2"

    subentry_id = next(
        sid for sid, sub in config_entry.subentries.items() if sub.unique_id == "102"
    )
    hass.config_entries.async_remove_subentry(config_entry, subentry_id)
    await hass.async_block_till_done()
    assert not device_registry.async_get_devices(identifiers={(DOMAIN, "102")})
    assert hass.states.get("sensor.test_ridge_wind_speed") is None


async def test_unload(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """The entry unloads."""
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_diagnostics(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """Diagnostics hide the key and station locations."""
    await _setup(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["entry"]["data"]["api_key"] == "**REDACTED**"
    assert diag["stations"]["101"]["latitude"] == "**REDACTED**"
    assert diag["stations"]["101"]["wind_speed"] == 5.4
    assert diag["stations"]["103"]["error_code"] == "no_data"
    assert SOURCE_LIVE in str(diag["entry"]["subentries"])
