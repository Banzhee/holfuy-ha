"""Sensors for Holfuy weather stations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .api import HolfuyMeasurement
from .const import CONF_STATION_ID, SUBENTRY_TYPE_STATION
from .coordinator import HolfuyConfigEntry, HolfuyCoordinator
from .entity import HolfuyEntity

PARALLEL_UPDATES = 0

CARDINAL_DIRECTIONS = [
    "n", "nne", "ne", "ene", "e", "ese", "se", "sse",
    "s", "ssw", "sw", "wsw", "w", "wnw", "nw", "nnw",
]  # fmt: skip


def cardinal_direction(degrees: float | None) -> str | None:
    """Return the 16-point compass direction for a bearing in degrees."""
    if degrees is None:
        return None
    return CARDINAL_DIRECTIONS[int((degrees % 360) / 22.5 + 0.5) % 16]


@dataclass(frozen=True, kw_only=True)
class HolfuySensorEntityDescription(SensorEntityDescription):
    """Describes a Holfuy sensor."""

    value_fn: Callable[[HolfuyMeasurement], StateType | datetime]
    # Create the sensor for every station, even before it reports a value.
    # Other sensors are created once the station first reports a value, so
    # stations without a humidity sensor get no humidity entity.
    always_create: bool = False


SENSORS: tuple[HolfuySensorEntityDescription, ...] = (
    HolfuySensorEntityDescription(
        key="wind_speed",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda m: m.wind_speed,
        always_create=True,
    ),
    HolfuySensorEntityDescription(
        key="wind_gust",
        translation_key="wind_gust",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda m: m.wind_gust,
        always_create=True,
    ),
    HolfuySensorEntityDescription(
        key="wind_speed_min",
        translation_key="wind_speed_min",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value_fn=lambda m: m.wind_speed_min,
    ),
    HolfuySensorEntityDescription(
        key="wind_direction",
        device_class=SensorDeviceClass.WIND_DIRECTION,
        native_unit_of_measurement=DEGREE,
        state_class=SensorStateClass.MEASUREMENT_ANGLE,
        suggested_display_precision=0,
        value_fn=lambda m: m.wind_direction,
        always_create=True,
    ),
    HolfuySensorEntityDescription(
        key="wind_direction_cardinal",
        translation_key="wind_direction_cardinal",
        device_class=SensorDeviceClass.ENUM,
        options=CARDINAL_DIRECTIONS,
        value_fn=lambda m: cardinal_direction(m.wind_direction),
        always_create=True,
    ),
    HolfuySensorEntityDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda m: m.temperature,
    ),
    HolfuySensorEntityDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda m: m.humidity,
    ),
    HolfuySensorEntityDescription(
        key="pressure",
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=UnitOfPressure.HPA,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda m: m.pressure,
    ),
    HolfuySensorEntityDescription(
        key="rain",
        translation_key="rain",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda m: m.rain,
    ),
    HolfuySensorEntityDescription(
        key="daily_max_temperature",
        translation_key="daily_max_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda m: m.daily_max_temperature,
    ),
    HolfuySensorEntityDescription(
        key="daily_min_temperature",
        translation_key="daily_min_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda m: m.daily_min_temperature,
    ),
    HolfuySensorEntityDescription(
        key="daily_rain",
        translation_key="daily_rain",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1,
        value_fn=lambda m: m.daily_rain,
    ),
    HolfuySensorEntityDescription(
        key="battery_voltage",
        translation_key="battery_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
        value_fn=lambda m: m.battery,
    ),
    HolfuySensorEntityDescription(
        key="last_update",
        translation_key="last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda m: m.updated,
        always_create=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HolfuyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors for each station of the entry."""
    coordinator = entry.runtime_data
    # Entities from earlier runs are created right away, even if the
    # station is quiet now, so they don't show as "no longer provided".
    registered = {
        reg_entry.unique_id
        for reg_entry in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    added: set[str] = set()

    @callback
    def _async_add_new_sensors() -> None:
        for subentry_id, subentry in entry.subentries.items():
            if subentry.subentry_type != SUBENTRY_TYPE_STATION:
                continue
            station_id = subentry.data[CONF_STATION_ID]
            measurement = (coordinator.data or {}).get(station_id)
            new_sensors: list[HolfuySensor] = []
            for description in SENSORS:
                unique_id = f"{station_id}_{description.key}"
                if unique_id in added:
                    continue
                if (
                    description.always_create
                    or unique_id in registered
                    or (
                        measurement is not None
                        and measurement.ok
                        and description.value_fn(measurement) is not None
                    )
                ):
                    added.add(unique_id)
                    new_sensors.append(HolfuySensor(coordinator, subentry, description))
            if new_sensors:
                async_add_entities(new_sensors, config_subentry_id=subentry_id)

    _async_add_new_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_sensors))


class HolfuySensor(HolfuyEntity, SensorEntity):
    """A Holfuy station sensor."""

    entity_description: HolfuySensorEntityDescription

    def __init__(
        self,
        coordinator: HolfuyCoordinator,
        subentry: ConfigSubentry,
        description: HolfuySensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, subentry)
        self.entity_description = description
        self._attr_unique_id = f"{self.station_id}_{description.key}"

    @property
    def native_value(self) -> StateType | datetime:
        """Return the sensor value."""
        measurement = self.measurement
        if measurement is None or not measurement.ok:
            return None
        return self.entity_description.value_fn(measurement)
