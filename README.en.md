# Home Assistant setup for apartments with a COMMAX wall pad

[한국어](README.md) | **English**

A Home Assistant configuration and web dashboard built for Korean apartments with a COMMAX IoT wall pad. It shows and controls heating, ventilation, air quality, utility meters, an air purifier and a robot vacuum in one place.

> **Before you start:** This was made for Korean apartments: ondol floor heating, built-in ventilation and AirKorea air data. The dashboard, notifications, chatbot replies and AI tool descriptions are in Korean. If you live elsewhere, please adapt the entities, thresholds, schedule and data sources yourself. No support is provided.

## Screens

All screens below show **sample data**, not records from a real home.

![Dashboard with temperature, air quality and the heating schedule](docs/desktop-light.png)

One chart compares air quality with ventilation and purifier activity.

![CO2 and PM2.5 chart with device activity](docs/air-chart.png)

| Dark mode | Phone |
|---|---|
| <img src="docs/desktop-dark.png" width="560" alt="Dashboard in dark mode"> | <img src="docs/mobile.png" width="220" alt="Dashboard on a phone"> |

To see the same screens without Home Assistant, run `python dash/server.py --mock` and open `http://127.0.0.1:8090`.

## What you get

- **Everything on one screen:** no need to open separate apps for the wall pad, purifier and vacuum.
- **Ventilation that follows the air:** it turns on and speeds up as CO2 rises, and turns off when the air is clean.
- **Outdoor dust check:** when outdoor PM2.5 is high, scheduled and dust-triggered ventilation is blocked. High CO2 still turns ventilation on.
- **Forgotten fan turns off:** ventilation left on from the wall pad stops after 1 hour if the air is clean.
- **Heating by time of day:** set temperatures change for waking up, leaving, coming home and sleeping. Rooms you turned off stay off.
- **Control through an AI assistant:** tell your own assistant "clean the living room" or "we're away from tomorrow until Sunday". [How to connect](docs/ai-assistant.en.md)
- **Longer trips:** heating is lowered while you are away and warms up again before you return. If a room gets too cold, its temperature is raised.
- **A record with causes:** see what changed, when, and whether an automation or the wall pad did it. Hourly statistics are kept permanently.
- **Failure alerts:** Telegram tells you when a command did not take effect or the COMMAX connection is lost.

### Measured effect

In one home, after adjusting the ventilation thresholds and raising the hold time from 5 to 20 minutes, ventilation went from **about 12 starts a day to 1 or 2**. This compares about 1 week before with about 3 weeks after. Weather and daily habits were not corrected for, and the thresholds in this repository were changed once more after that.

Savings on heating or electricity bills were **not measured**.

## Please note

- This is an **unofficial** project, not affiliated with COMMAX, LG or AirKorea. Check their terms of service yourself. You are responsible for any account restrictions or malfunctions.
- Do not poll the cloud more often than every 60 seconds.
- Do not expose the Home Assistant or dashboard ports to the internet. The dashboard has no login and can control devices.
- Gas valve and door lock control is left out on purpose.
- Schedules and thresholds are examples. Change them to suit your home.

## Contents

| Path | What it is |
|---|---|
| `docker-compose.yml` | Home Assistant, Mosquitto, Telegram chatbot, dashboard, AI assistant endpoint |
| `ha-config/packages/auto_vent.yaml` | Ventilation based on CO2, PM2.5 and outdoor air, plus scheduled ventilation |
| `ha-config/packages/routines.yaml` | Winter heating schedule and away heating |
| `ha-config/packages/preheat.yaml` | Calculates when to start preheating before you get home (automatic use is off by default) |
| `ha-config/packages/leak.yaml` | Alerts when water runs too long, or runs while you are away |
| `ha-config/packages/appliance.yaml` | Alerts when the washer, dishwasher and similar appliances finish |
| `ha-config/packages/energy_cost.yaml` | Estimates the electricity bill and progressive tier (Korean residential rates) |
| `ha-config/packages/weekly_report.yaml` | Weekly report on Monday morning |
| `ha-config/packages/purifier.yaml` | LG air purifier speed and power |
| `ha-config/packages/vacuum.yaml` | Ecovacs robot vacuum schedule |
| `ha-config/packages/phase2_data.yaml` | Meter sensors and lost-connection detection |
| `ha-config/packages/telegram*.yaml` | Alerts and the chatbot connection |
| `dash/` | Web dashboard (server uses only the Python standard library) |
| `relay/relay.py` | Chatbot that turns Telegram messages into allowlisted actions |
| `relay/mcp_server.py` | MCP server that lets an AI assistant call the same actions |
| `patches/` | Patches for the `commax_iot` integration (manual fan speed, light brightness) |
| `scripts/` | Control history logging, device list anonymizer |

## Installation

1. Clone this repository to `~/homeassistant` on your server.
2. Download [yoonpooh/homeassistant-commax-iot](https://github.com/yoonpooh/homeassistant-commax-iot) and copy `custom_components/commax_iot` into `ha-config/custom_components/`. The patches are based on commit `3f7c8dd`.
   ```bash
   cd ~/homeassistant/ha-config
   patch -p0 < ../patches/commax-fan-manual.patch
   patch -p0 < ../patches/commax-dimmer-number.patch
   ```
3. Copy `ha-config/secrets.example.yaml` to `secrets.yaml` and add your AirKorea key from the [Korean public data portal](https://www.data.go.kr). Keep a space after the colon.
4. Set `stationName` in `auto_vent.yaml` to the monitoring station nearest you.
5. Run `docker compose up -d homeassistant mosquitto`, then add the COMMAX integration and your other devices in Home Assistant.
6. Save a Home Assistant long-lived access token to `~/.ha_token` and run `chmod 600 ~/.ha_token`.
7. Run `bash scripts/control-log.sh` once, then start the dashboard with `docker compose up -d dash`. By default it opens only on the server itself, at `127.0.0.1:8090`. To open it on your VPN address, set `DASH_BIND` in `.env`.
8. For the chatbot, copy `relay/relay.env.example` to `relay.env`, add your NVIDIA API key and start `exaone-relay`.
9. To use an AI assistant, follow [Connect an AI assistant](docs/ai-assistant.en.md) and start `ai-mcp`. Only devices you allow can connect.

Delete the package files for devices you do not have.

## Match your entity names

Device names differ in every home. This setup uses names such as `climate.geosil` (living room), `climate.cimsil1` (bedroom 1), `fan.hwangi01` (ventilation) and `weather.jib` (weather). Look up your own entity names in Home Assistant and change them in `ha-config`, `dash` and `relay` together. If you change the heating schedule, also change `SLOTS_WEEKDAY` in `dash/server.py`.

## Tests

```bash
python dash/test_server.py
pip install jinja2 pyyaml
python tests/test_vent_level.py
cd relay && python test_away.py && python test_mcp.py
```

## License

MIT. `patches/` contains parts of [yoonpooh/homeassistant-commax-iot](https://github.com/yoonpooh/homeassistant-commax-iot) (MIT). Libraries in `dash/vendor/` keep their own licenses.
