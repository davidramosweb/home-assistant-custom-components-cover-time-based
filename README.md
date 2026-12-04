# Cover Time Based

A Home Assistant cover for roller shutters, blinds and awnings moved by two relays: one opens and the other closes. There is no position sensor, so the cover estimates its position from how long each relay has been on.

For example, an Aqara double wall switch or dual relay with a standard four-wire roller shutter motor.

<a href='https://ko-fi.com/A0A12HZT1' target='_blank'><img height='36' style='border:0px;height:36px;' src='https://cdn.ko-fi.com/cdn/kofi4.png?v=2' border='0' alt='Buy Me a Coffee at ko-fi.com' /></a>

## Requirements

Home Assistant 2024.11 or newer. Version 2.0.0 was tested with 2026.10 and 2026.12.

## Installation

- **Marketplace** (Home Assistant 2026.11 or newer): go to **Settings** > **Marketplace**, select **Add from link** and enter `davidramosweb/home-assistant-custom-components-cover-time-based`. Install **Cover Time Based** and restart Home Assistant.
- **HACS** (older releases): add this repository as a custom repository of type *Integration*, install **Cover Time Based** and restart Home Assistant.
- **Manually**: copy `custom_components/cover_time_based` into `<config>/custom_components/` and restart Home Assistant.

## Configuration

Add the covers to `configuration.yaml`:

```yaml
cover:
  - platform: cover_time_based
    devices:
      room_rolling_shutter:
        name: Room Rolling Shutter
        open_switch_entity_id: switch.wall_switch_right
        close_switch_entity_id: switch.wall_switch_left
        travelling_time_down: 23
        travelling_time_up: 25
      awning:
        name: Awning
        open_switch_entity_id: switch.awning_open
        close_switch_entity_id: switch.awning_close
        travelling_time_down: 47
        travelling_time_up: 50
        extra_travelling_time_down: 10
        full_travel_at_ends: true
```

| Option | Required | Default | Description |
|---|---|---|---|
| `open_switch_entity_id` | yes | | Entity switched on to open the cover: a switch, a light, an input boolean or anything else `homeassistant.turn_on` accepts. |
| `close_switch_entity_id` | yes | | Entity switched on to close the cover. |
| `name` | no | the key | Name of the cover. |
| `unique_id` | no | the key | ID of the cover in the entity registry. |
| `travelling_time_down` | no | 25 | Seconds from fully open to fully closed. Decimals are allowed. |
| `travelling_time_up` | no | 25 | Seconds from fully closed to fully open. |
| `extra_travelling_time_down` | no | 0 | Seconds the close relay stays on after the cover is fully closed. |
| `extra_travelling_time_up` | no | 0 | Seconds the open relay stays on after the cover is fully open. |
| `full_travel_at_ends` | no | false | When opening or closing fully, keep the relay on for the whole travel time plus the extra time, even if the cover is already there or nearly there. This brings the estimate back in step with the end stops. Use it only with motors that stop by themselves at the ends. |
| `reverse_delay` | no | 1 | Seconds both relays stay off before the cover changes direction. |

Positions follow Home Assistant: 0 is closed and 100 is open. The last position is restored after a restart.

## Service

`cover_time_based.set_known_position` tells a cover where it really is, without moving it. Use it when the estimate no longer matches, for example after the cover was moved by other means:

```yaml
action: cover_time_based.set_known_position
target:
  entity_id: cover.room_rolling_shutter
data:
  position: 0
```

## Upgrading from 1.x

Existing configurations keep working without changes.

- **No requirements**: the `xknx==0.9.4` requirement is gone. It replaced the newer xknx that Home Assistant's KNX integration needs.
- **Unique IDs**: each cover gets a unique ID, its key under `devices`, so its area, name and other settings can be changed from the UI. Entity IDs stay the same. Keys must be unique across all `cover_time_based` entries; set `unique_id` on a cover if two of them share a key.
- **Extra travelling time**: it no longer blocks Home Assistant. Recent releases stop the old blocking wait with an error, which left the relay on.
- **Relays**: the other relay is switched off, and the call has finished, before a relay is switched on. The cover waits `reverse_delay` seconds before changing direction.
- **State updates**: the position is published once per second while moving instead of ten times, and the relays are stopped at the exact time.
- **Attributes**: the travelling times show up again as state attributes.
- **Aliases**: `aliases` is still accepted but no longer used.

## Development

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and need Python 3.14:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

## License

MIT
