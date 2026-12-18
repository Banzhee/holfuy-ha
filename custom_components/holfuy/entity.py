"""Base entity for the Holfuy integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import HolfuyMeasurement
from .const import ATTRIBUTION, CONF_STATION_ID, DOMAIN, STATION_URL
from .coordinator import HolfuyCoordinator


class HolfuyEntity(CoordinatorEntity[HolfuyCoordinator]):
    """An entity that belongs to one Holfuy station."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: HolfuyCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.station_id: int = subentry.data[CONF_STATION_ID]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(self.station_id))},
            name=subentry.title,
            manufacturer="Holfuy",
            model="Weather station",
            serial_number=str(self.station_id),
            configuration_url=STATION_URL.format(station_id=self.station_id),
        )

    @property
    def measurement(self) -> HolfuyMeasurement | None:
        """Return the station's newest reading."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self.station_id)

    @property
    def available(self) -> bool:
        """Return True if the station sent data."""
        measurement = self.measurement
        return super().available and measurement is not None and measurement.ok
