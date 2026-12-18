"""The Holfuy integration."""

from __future__ import annotations

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HolfuyClient
from .coordinator import HolfuyConfigEntry, HolfuyCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: HolfuyConfigEntry) -> bool:
    """Set up Holfuy from a config entry."""
    client = HolfuyClient(async_get_clientsession(hass), entry.data.get(CONF_API_KEY))
    coordinator = HolfuyCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Reload when options change or a station is added or removed.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HolfuyConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: HolfuyConfigEntry) -> None:
    """Reload the entry after a change."""
    await hass.config_entries.async_reload(entry.entry_id)
