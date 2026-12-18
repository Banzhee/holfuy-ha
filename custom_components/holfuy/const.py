"""Constants for the Holfuy integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "holfuy"
LOGGER = logging.getLogger(__package__)

ATTRIBUTION: Final = "Data provided by Holfuy"

SUBENTRY_TYPE_STATION: Final = "station"

CONF_STATION_ID: Final = "station_id"
CONF_STATIONS: Final = "stations"
CONF_SOURCE: Final = "source"

# Where a station's data comes from.
# "live": the keyed live API (https://api.holfuy.com/live/), needs an API key.
# "public": the free API for public stations (https://api.holfuy.com/).
SOURCE_LIVE: Final = "live"
SOURCE_PUBLIC: Final = "public"

# Holfuy asks clients to call the API at most once per minute.
MIN_SCAN_INTERVAL: Final = timedelta(minutes=1)
MAX_SCAN_INTERVAL: Final = timedelta(hours=1)
DEFAULT_SCAN_INTERVAL_LIVE: Final = timedelta(minutes=1)
# The public API serves averaged data that changes less often.
DEFAULT_SCAN_INTERVAL_PUBLIC: Final = timedelta(minutes=5)

STATION_URL: Final = "https://holfuy.com/en/weather/{station_id}"
