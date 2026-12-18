"""Tests for the Holfuy translations."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import FakeHolfuy

TRANSLATIONS = Path(__file__).parent.parent / "custom_components/holfuy/translations"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _flatten(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Return {"a.b.c": text} for a nested translation dict."""
    flat: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            flat |= _flatten(value, f"{path}.")
        else:
            flat[path] = value
    return flat


def _load(name: str) -> dict[str, str]:
    return _flatten(json.loads((TRANSLATIONS / name).read_text(encoding="utf-8")))


OTHER_LANGUAGES = sorted(
    p.name for p in TRANSLATIONS.glob("*.json") if p.name != "en.json"
)


def test_norwegian_exists() -> None:
    """The Norwegian Bokmål translation is present."""
    assert "nb.json" in OTHER_LANGUAGES


@pytest.mark.parametrize("name", OTHER_LANGUAGES)
def test_same_keys_and_placeholders(name: str) -> None:
    """Each translation has the English keys and the same placeholders."""
    english = _load("en.json")
    other = _load(name)
    assert sorted(other) == sorted(english)
    for path, text in english.items():
        assert sorted(PLACEHOLDER.findall(other[path])) == sorted(
            PLACEHOLDER.findall(text)
        ), path
        assert other[path].strip(), path


async def test_norwegian_entity_names(
    hass: HomeAssistant, holfuy: FakeHolfuy, config_entry: MockConfigEntry
) -> None:
    """With Norwegian as the system language, sensors get Norwegian names."""
    hass.config.language = "nb"
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    for entity_id, name in (
        ("sensor.test_fjord_vindkast", "Test Fjord Vindkast"),
        (
            "sensor.test_fjord_dagens_hoyeste_temperatur",
            "Test Fjord Dagens høyeste temperatur",
        ),
        ("sensor.test_fjord_nedbor_i_dag", "Test Fjord Nedbør i dag"),
        ("sensor.test_fjord_siste_maling", "Test Fjord Siste måling"),
    ):
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.attributes["friendly_name"] == name
