"""Cover driven by two relays whose position is estimated from travel time."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from functools import partial
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    PLATFORM_SCHEMA as COVER_PLATFORM_SCHEMA,
    CoverEntity,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_NAME,
    CONF_UNIQUE_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType

from . import DOMAIN
from .travelcalculator import (
    POSITION_CLOSED,
    POSITION_OPEN,
    TravelCalculator,
    TravelDirection,
)

_LOGGER = logging.getLogger(__name__)

CONF_DEVICES = "devices"
CONF_ALIASES = "aliases"
CONF_OPEN_SWITCH_ENTITY_ID = "open_switch_entity_id"
CONF_CLOSE_SWITCH_ENTITY_ID = "close_switch_entity_id"
CONF_TRAVELLING_TIME_DOWN = "travelling_time_down"
CONF_TRAVELLING_TIME_UP = "travelling_time_up"
CONF_EXTRA_TRAVELLING_TIME_DOWN = "extra_travelling_time_down"
CONF_EXTRA_TRAVELLING_TIME_UP = "extra_travelling_time_up"
CONF_FULL_TRAVEL_AT_ENDS = "full_travel_at_ends"
CONF_REVERSE_DELAY = "reverse_delay"

DEFAULT_TRAVEL_TIME = 25
DEFAULT_REVERSE_DELAY = 1.0

SERVICE_SET_KNOWN_POSITION = "set_known_position"

# How often the position shown in Home Assistant is refreshed while moving.
UPDATE_INTERVAL = timedelta(seconds=1)

TRAVEL_TIME = vol.All(vol.Coerce(float), vol.Range(min=1, max=600))
EXTRA_TIME = vol.All(vol.Coerce(float), vol.Range(min=0, max=300))

DEVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME): cv.string,
        vol.Optional(CONF_UNIQUE_ID): cv.string,
        vol.Required(CONF_OPEN_SWITCH_ENTITY_ID): cv.entity_id,
        vol.Required(CONF_CLOSE_SWITCH_ENTITY_ID): cv.entity_id,
        vol.Optional(
            CONF_TRAVELLING_TIME_DOWN, default=DEFAULT_TRAVEL_TIME
        ): TRAVEL_TIME,
        vol.Optional(CONF_TRAVELLING_TIME_UP, default=DEFAULT_TRAVEL_TIME): TRAVEL_TIME,
        vol.Optional(CONF_EXTRA_TRAVELLING_TIME_DOWN, default=0): EXTRA_TIME,
        vol.Optional(CONF_EXTRA_TRAVELLING_TIME_UP, default=0): EXTRA_TIME,
        vol.Optional(CONF_FULL_TRAVEL_AT_ENDS, default=False): cv.boolean,
        vol.Optional(CONF_REVERSE_DELAY, default=DEFAULT_REVERSE_DELAY): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=10)
        ),
        # No longer used. Still accepted so older configurations keep working.
        vol.Optional(CONF_ALIASES): vol.All(cv.ensure_list, [cv.string]),
    }
)

PLATFORM_SCHEMA = COVER_PLATFORM_SCHEMA.extend(
    {vol.Optional(CONF_DEVICES, default={}): cv.schema_with_slug_keys(DEVICE_SCHEMA)}
)


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Set up the covers listed under devices."""
    async_add_entities(
        CoverTimeBased(key, device) for key, device in config[CONF_DEVICES].items()
    )
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_SET_KNOWN_POSITION,
        {
            vol.Required(ATTR_POSITION): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100)
            )
        },
        "async_set_known_position",
    )


class CoverTimeBased(CoverEntity, RestoreEntity):
    """A cover moved by an open relay and a close relay."""

    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
    )

    def __init__(self, key: str, config: ConfigType) -> None:
        """Initialize the cover from its configuration."""
        self._attr_name = config.get(CONF_NAME, key)
        self._attr_unique_id = config.get(CONF_UNIQUE_ID, key)
        self._open_switch: str = config[CONF_OPEN_SWITCH_ENTITY_ID]
        self._close_switch: str = config[CONF_CLOSE_SWITCH_ENTITY_ID]
        self._extra_time = {
            TravelDirection.UP: config[CONF_EXTRA_TRAVELLING_TIME_UP],
            TravelDirection.DOWN: config[CONF_EXTRA_TRAVELLING_TIME_DOWN],
        }
        self._full_travel_at_ends: bool = config[CONF_FULL_TRAVEL_AT_ENDS]
        self._reverse_delay: float = config[CONF_REVERSE_DELAY]
        self._tc = TravelCalculator(
            config[CONF_TRAVELLING_TIME_DOWN], config[CONF_TRAVELLING_TIME_UP]
        )
        # Relay this entity last switched on, STOPPED when both are off.
        self._relay = TravelDirection.STOPPED
        self._lock = asyncio.Lock()
        # Bumped by every command, so timers of an older command do nothing.
        self._run = 0
        self._unsub_stop: CALLBACK_TYPE | None = None
        self._unsub_refresh: CALLBACK_TYPE | None = None
        self._attr_extra_state_attributes = {
            CONF_TRAVELLING_TIME_DOWN: config[CONF_TRAVELLING_TIME_DOWN],
            CONF_TRAVELLING_TIME_UP: config[CONF_TRAVELLING_TIME_UP],
        } | {
            name: config[name]
            for name in (CONF_EXTRA_TRAVELLING_TIME_DOWN, CONF_EXTRA_TRAVELLING_TIME_UP)
            if config[name]
        }

    async def async_added_to_hass(self) -> None:
        """Restore the last known position."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is None:
            return
        if (position := last.attributes.get(ATTR_CURRENT_POSITION)) is not None:
            self._tc.set_position(float(position))
        elif last.state == CoverState.CLOSED:
            self._tc.set_position(POSITION_CLOSED)
        elif last.state == CoverState.OPEN:
            self._tc.set_position(POSITION_OPEN)

    async def async_will_remove_from_hass(self) -> None:
        """Cancel pending timers."""
        self._run += 1
        self._cancel_timers()

    @property
    def current_cover_position(self) -> int | None:
        """Return the estimated position, 0 closed and 100 open."""
        position = self._tc.current_position()
        return None if position is None else round(position)

    @property
    def is_closed(self) -> bool | None:
        """Return whether the cover is closed, None if unknown."""
        position = self.current_cover_position
        return None if position is None else position == POSITION_CLOSED

    @property
    def is_opening(self) -> bool:
        """Return whether the estimated position is going up."""
        return (
            self._tc.direction is TravelDirection.UP and not self._tc.position_reached()
        )

    @property
    def is_closing(self) -> bool:
        """Return whether the estimated position is going down."""
        return (
            self._tc.direction is TravelDirection.DOWN
            and not self._tc.position_reached()
        )

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        await self._async_move(POSITION_OPEN)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        await self._async_move(POSITION_CLOSED)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move the cover to a position."""
        await self._async_move(float(kwargs[ATTR_POSITION]))

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover and switch both relays off."""
        async with self._lock:
            self._run += 1
            self._cancel_timers()
            self._tc.stop()
            await self._async_relays_off()
            self.async_write_ha_state()

    async def async_set_known_position(self, position: int) -> None:
        """Set where the cover really is, without moving it."""
        async with self._lock:
            self._run += 1
            self._cancel_timers()
            if self._relay is not TravelDirection.STOPPED:
                await self._async_relays_off()
            self._tc.set_position(position)
            self.async_write_ha_state()

    async def _async_move(self, target: float) -> None:
        """Run the relays until the cover reaches target."""
        async with self._lock:
            current = self._tc.current_position()
            at_end = target in (POSITION_CLOSED, POSITION_OPEN)
            if current is None and not at_end:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="position_unknown",
                    translation_placeholders={"entity_id": self.entity_id},
                )
            resync = at_end and self._full_travel_at_ends
            if current == target and not resync:
                return

            if current is None or target == current:
                # Unknown position, or a full travel requested at an end.
                direction = (
                    TravelDirection.UP
                    if target == POSITION_OPEN
                    else TravelDirection.DOWN
                )
            else:
                direction = (
                    TravelDirection.UP if target > current else TravelDirection.DOWN
                )

            self._run += 1
            run = self._run
            self._cancel_timers()

            if self._relay not in (TravelDirection.STOPPED, direction):
                # Stop the motor and let it settle before turning the other way.
                self._tc.stop()
                await self._async_relays_off()
                self.async_write_ha_state()
                await self._async_pause(self._reverse_delay)

            travel = self._tc.start_travel(target)
            duration = travel
            if at_end:
                if self._full_travel_at_ends:
                    duration = max(duration, self._tc.travel_time(direction))
                duration += self._extra_time[direction]

            try:
                await self._async_relay_on(direction)
            except HomeAssistantError:
                self._tc.stop()
                self.async_write_ha_state()
                raise

            self._unsub_stop = async_call_later(
                self.hass, duration, partial(self._async_end_of_travel, run, target)
            )
            if travel:
                self._unsub_refresh = async_track_time_interval(
                    self.hass, self._async_refresh, UPDATE_INTERVAL
                )
            _LOGGER.debug(
                "%s: going %s to %s, relay on for %.1f s",
                self.entity_id,
                direction.value,
                target,
                duration,
            )
            self.async_write_ha_state()

    async def _async_end_of_travel(
        self, run: int, target: float, _now: datetime
    ) -> None:
        """Switch the relays off once the travel time is over."""
        async with self._lock:
            if run != self._run:
                return
            self._unsub_stop = None
            self._cancel_timers()
            self._tc.set_position(target)
            _LOGGER.debug("%s: travel to %s finished", self.entity_id, target)
            await self._async_relays_off()
            self.async_write_ha_state()

    @callback
    def _async_refresh(self, _now: datetime) -> None:
        """Publish the estimated position while moving."""
        if self._tc.position_reached() and self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None
        self.async_write_ha_state()

    @callback
    def _cancel_timers(self) -> None:
        if self._unsub_stop:
            self._unsub_stop()
            self._unsub_stop = None
        if self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None

    async def _async_pause(self, seconds: float) -> None:
        if seconds:
            await asyncio.sleep(seconds)

    async def _async_relay_on(self, direction: TravelDirection) -> None:
        """Switch on the relay for direction, after the other one is off."""
        if self._relay is direction:
            return
        on, off = (
            (self._open_switch, self._close_switch)
            if direction is TravelDirection.UP
            else (self._close_switch, self._open_switch)
        )
        await self._async_switch(SERVICE_TURN_OFF, off)
        await self._async_switch(SERVICE_TURN_ON, on)
        self._relay = direction

    async def _async_relays_off(self) -> None:
        self._relay = TravelDirection.STOPPED
        await self._async_switch(SERVICE_TURN_OFF, self._close_switch)
        await self._async_switch(SERVICE_TURN_OFF, self._open_switch)

    async def _async_switch(self, service: str, entity_id: str) -> None:
        # Blocking, so each relay has changed before the next call is made.
        await self.hass.services.async_call(
            "homeassistant",
            service,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=self._context,
        )
