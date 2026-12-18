<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/holfuy/brand/dark_icon.png">
    <img src="custom_components/holfuy/brand/icon.png" alt="Holfuy" width="128">
  </picture>
</p>

# Holfuy for Home Assistant

A custom integration that brings wind and weather readings from
[Holfuy](https://holfuy.com) weather stations into Home Assistant.

You can use it with or without an API key:

- **With a Holfuy API key**, you get the newest live readings from the stations
  your key has access to, including daily extremes and battery voltage.
- **Without a key**, you get averaged readings from any public station through
  Holfuy's free API.

One entry can mix both. Stations your key doesn't cover are read from the free
API if they are public.

> This is a community project. It is not made or supported by Holfuy.

## Installation

### HACS

1. In HACS, open the menu in the top right and choose **Custom repositories**.
2. Add `https://github.com/Banzhee/holfuy-ha` with the type **Integration**.
3. Search for **Holfuy**, download it, and restart Home Assistant.

### Manual

Copy `custom_components/holfuy` into the `custom_components` folder of your
Home Assistant configuration, then restart Home Assistant.

## Setup

1. Go to **Settings → Devices & services → Add integration** and pick **Holfuy**.
2. Enter your **API key**, or leave it empty to use public stations only.
3. Choose the **stations** to monitor:
   - With a key, the stations it has access to are listed and selected.
   - You can also type station IDs, separated by commas. The ID is the number
     at the end of a station's page address. For
     `https://holfuy.com/en/weather/101` it is `101`. You can paste the
     address itself too.

Each station becomes its own device.

### Adding and removing stations

Open the Holfuy entry under **Settings → Devices & services** and choose
**Add station**. To stop monitoring a station, delete it from the same page.
Its device and sensors are removed with it.

### Changing the API key

Choose **Reconfigure** on the Holfuy entry to add, replace or remove the key.
When you add a key, public stations it covers switch to live data. If Holfuy
rejects the key later, Home Assistant asks you for a new one.

### Update interval

Choose **Configure** on the Holfuy entry to set how often data is fetched. The
default is 1 minute with a key and 5 minutes without one. Holfuy allows at most
one request per minute, so you can't go lower than that.

## Sensors

| Sensor | Unit | Notes |
| --- | --- | --- |
| Wind speed | m/s | |
| Wind gust | m/s | |
| Minimum wind speed | m/s | Disabled by default |
| Wind direction | ° | |
| Wind direction compass | N, NNE, … | 16 compass points |
| Temperature | °C | |
| Humidity | % | If the station has the sensor |
| Atmospheric pressure | hPa | If the station has the sensor |
| Rain | mm | If the station has the sensor |
| Today's maximum and minimum temperature | °C | API key only |
| Rain today | mm | API key only, if the station has a rain sensor |
| Battery voltage | V | API key only, diagnostic |
| Last reading | time | Diagnostic |

Wind, direction and last reading sensors are created for every station. The
others appear once a station reports a value for them, so you don't get empty
sensors for hardware a station doesn't have.

Home Assistant shows wind speed in your unit system's default (km/h for
metric). To see m/s or knots instead, open a wind sensor, choose the settings
icon, and change **Unit of measurement**.

When a station stops sending data, its sensors become unavailable until it
reports again.

## Languages

The setup screens and sensor names are available in English and Norwegian
Bokmål. Home Assistant picks the language from your profile and system
settings. Sensor names such as wind speed, temperature and humidity come from
Home Assistant itself, so they follow its own translations.

## Notes

- **Attribution.** Holfuy's API terms ask that Holfuy is named as the data
  source. The sensors carry the attribution "Data provided by Holfuy". If you
  show the data publicly, credit Holfuy and link to the station's page.
- **Free API data** is averaged and changes less often than live data.
- Station owners can turn off API access to their stations. Such stations can't
  be added.
- The icon ships in the integration's `brand` folder. Newer Home Assistant
  versions show it; older ones show a placeholder.

## Development

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt ruff
.venv/bin/pytest
.venv/bin/ruff check .
```

The tests run against a fake Holfuy API, so they need neither a key nor a
network connection.

## License

[MIT](LICENSE)
