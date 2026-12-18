"""Tests for the Holfuy config flow."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER, ConfigSubentry
from homeassistant.const import CONF_API_KEY, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.holfuy.config_flow import StationError, parse_station_ids
from custom_components.holfuy.const import (
    CONF_SOURCE,
    CONF_STATION_ID,
    CONF_STATIONS,
    DOMAIN,
    SOURCE_LIVE,
    SOURCE_PUBLIC,
    SUBENTRY_TYPE_STATION,
)

from .conftest import API_KEY, FakeHolfuy, station_subentry

pytestmark = pytest.mark.usefixtures("no_setup")


def _stations(entry) -> dict[int, tuple[str, str]]:
    """Return {station id: (title, source)} for an entry."""
    return {
        sub.data[CONF_STATION_ID]: (sub.title, sub.data[CONF_SOURCE])
        for sub in entry.subentries.values()
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("101", [101]),
        (" 101, 1033;12 7 ", [101, 1033, 12, 7]),
        ("101,101", [101]),
        (["101", "102, 103"], [101, 102, 103]),
        ("https://holfuy.com/en/weather/1033", [1033]),
        ("holfuy.com/de/data/55/", [55]),
        ("", []),
        (None, []),
    ],
)
def test_parse_station_ids(value, expected) -> None:
    """Station IDs are parsed from text, lists and holfuy.com addresses."""
    assert parse_station_ids(value) == expected


@pytest.mark.parametrize("value", ["abc", "101, x", "0", "-5"])
def test_parse_bad_station_ids(value) -> None:
    """Anything that is not an ID is rejected."""
    with pytest.raises(StationError):
        parse_station_ids(value)


async def test_public_flow(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """Without a key, public stations are added by ID."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "stations"
    assert holfuy.calls == []

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATIONS: "201, 203"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Holfuy public stations"
    assert result["data"] == {}
    entry = result["result"]
    assert _stations(entry) == {
        201: ("Public Hill", SOURCE_PUBLIC),
        203: ("Quiet Bay", SOURCE_PUBLIC),
    }
    assert {sub.unique_id for sub in entry.subentries.values()} == {"201", "203"}


async def test_key_flow(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """With a key, the stations it can read are offered and preselected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY} "}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "stations"
    schema = result["data_schema"].schema
    (key,) = schema
    assert key.default() == ["101", "102", "103"]
    options = schema[key].config["options"]
    assert options[0] == {"value": "101", "label": "Test Fjord (101)"}

    # Mix a keyed station, a quiet keyed one and a public one the key can't read.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATIONS: ["101", "103", "201"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Holfuy"
    assert result["data"] == {CONF_API_KEY: API_KEY}
    assert _stations(result["result"]) == {
        101: ("Test Fjord", SOURCE_LIVE),
        103: ("Holfuy 103", SOURCE_LIVE),
        201: ("Public Hill", SOURCE_PUBLIC),
    }


async def test_invalid_key(hass: HomeAssistant, holfuy: FakeHolfuy) -> None:
    """A rejected key shows an error, and the flow can recover."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["step_id"] == "stations"


@pytest.mark.parametrize(
    ("exc", "error"), [(TimeoutError(), "cannot_connect"), (ValueError(), "unknown")]
)
async def test_key_check_errors(
    hass: HomeAssistant, holfuy: FakeHolfuy, exc: Exception, error: str
) -> None:
    """Connection problems while checking the key are shown."""
    holfuy.exc = exc
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["errors"] == {"base": error}


@pytest.mark.parametrize(
    ("api_key", "stations", "error", "station_id"),
    [
        (None, "abc", "invalid_station_id", "abc"),
        (None, " ", "no_stations", ""),
        (None, "999", "station_not_found", "999"),
        (None, "202", "station_api_disabled", "202"),
        (API_KEY, ["999"], "station_no_access", "999"),
        (API_KEY, [], "no_stations", ""),
    ],
)
async def test_station_errors(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    api_key: str | None,
    stations: str | list[str],
    error: str,
    station_id: str,
) -> None:
    """Stations that can't be read are explained."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: api_key} if api_key else {}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATIONS: stations}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_STATIONS: error}
    assert result["description_placeholders"] == {"station_id": station_id}


async def test_station_check_cannot_connect(
    hass: HomeAssistant, holfuy: FakeHolfuy
) -> None:
    """Connection problems while checking stations are shown."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    holfuy.exc = TimeoutError()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATIONS: "201"}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_station_in_other_entry(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """A station can only be set up once."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STATIONS: "201"}
    )
    assert result["errors"] == {CONF_STATIONS: "station_already_configured"}


async def test_duplicate_entries(
    hass: HomeAssistant,
    holfuy: FakeHolfuy,
    config_entry: MockConfigEntry,
    public_config_entry: MockConfigEntry,
) -> None:
    """The same key, or the free API, can only be set up once."""
    config_entry.add_to_hass(hass)
    public_config_entry.add_to_hass(hass)
    for user_input, reason in (
        ({CONF_API_KEY: API_KEY}, "already_configured"),
        ({}, "public_already_configured"),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == reason


async def test_add_station_with_key(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """A station is added to an entry with a key."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_TYPE_STATION),
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM
    # Only stations that are not set up yet are offered.
    options = result["data_schema"].schema[CONF_STATION_ID].config["options"]
    assert [option["value"] for option in options] == ["102"]

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "101"}
    )
    assert result["errors"] == {CONF_STATION_ID: "station_already_configured"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "102, 203"}
    )
    assert result["errors"] == {CONF_STATION_ID: "one_station"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "102"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Ridge"
    assert _stations(config_entry)[102] == ("Test Ridge", SOURCE_LIVE)


async def test_add_public_station(
    hass: HomeAssistant, holfuy: FakeHolfuy, public_config_entry: MockConfigEntry
) -> None:
    """A public station is added by its holfuy.com address."""
    public_config_entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (public_config_entry.entry_id, SUBENTRY_TYPE_STATION),
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STATION_ID: "999"}
    )
    assert result["errors"] == {CONF_STATION_ID: "station_not_found"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_STATION_ID: "https://holfuy.com/en/weather/102"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert _stations(public_config_entry)[102] == ("Test Ridge", SOURCE_PUBLIC)
    assert not any(url.path == "/live/" for url in holfuy.calls)


async def test_reauth(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """A new key can be entered after the old one is rejected."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    holfuy.api_key = "new-key"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-key"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == {CONF_API_KEY: "new-key"}


async def test_reconfigure_adds_key(
    hass: HomeAssistant, holfuy: FakeHolfuy, public_config_entry: MockConfigEntry
) -> None:
    """Adding a key moves public stations it covers to live data."""
    public_config_entry.add_to_hass(hass)
    hass.config_entries.async_add_subentry(
        public_config_entry,
        ConfigSubentry(**station_subentry(102, "Test Ridge", SOURCE_PUBLIC)),
    )
    result = await public_config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert public_config_entry.data == {CONF_API_KEY: API_KEY}
    assert _stations(public_config_entry) == {
        201: ("Public Hill", SOURCE_PUBLIC),
        102: ("Test Ridge", SOURCE_LIVE),
    }


async def test_reconfigure_cannot_drop_needed_key(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """The key can't be removed while live stations use it."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: ""}
    )
    assert result["errors"] == {"base": "api_key_required"}


async def test_options(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """The update interval can be changed."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    (key,) = result["data_schema"].schema
    assert key.default() == 60

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 300}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {CONF_SCAN_INTERVAL: 300}
