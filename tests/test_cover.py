"""Tests for the Cover Time Based cover."""

from datetime import timedelta
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.cover_time_based.cover import CoverTimeBased

COVER = "cover.test_cover"
UP = "input_boolean.up"
DOWN = "input_boolean.down"
OFF = (STATE_OFF, STATE_OFF)
OPENING = (STATE_ON, STATE_OFF)
CLOSING = (STATE_OFF, STATE_ON)


def device(**options) -> dict:
    """Config of a cover that takes 10 s to close and 20 s to open."""
    return {
        "name": "Test cover",
        "open_switch_entity_id": UP,
        "close_switch_entity_id": DOWN,
        "travelling_time_down": 10,
        "travelling_time_up": 20,
        "reverse_delay": 0,
    } | options


async def async_setup(
    hass: HomeAssistant,
    position: int | None = None,
    restore: State | None = None,
    **options,
) -> None:
    if position is not None:
        restore = State(
            COVER,
            CoverState.OPEN if position else CoverState.CLOSED,
            {ATTR_CURRENT_POSITION: position},
        )
    if restore is not None:
        mock_restore_cache(hass, [restore])
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"up": {}, "down": {}}}
    )
    assert await async_setup_component(
        hass,
        COVER_DOMAIN,
        {
            COVER_DOMAIN: {
                "platform": "cover_time_based",
                "devices": {"test_cover": device(**options)},
            }
        },
    )
    await hass.async_block_till_done()


def relays(hass: HomeAssistant) -> tuple[str, str]:
    return hass.states.get(UP).state, hass.states.get(DOWN).state


def position(hass: HomeAssistant) -> int | None:
    return hass.states.get(COVER).attributes.get(ATTR_CURRENT_POSITION)


def cover_state(hass: HomeAssistant) -> str:
    return hass.states.get(COVER).state


async def tick(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def call(
    hass: HomeAssistant, service: str, entity_id: str = COVER, **data
) -> None:
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def test_setup(hass: HomeAssistant) -> None:
    await async_setup(hass)
    state = hass.states.get(COVER)
    assert state.state == STATE_UNKNOWN
    assert state.attributes["supported_features"] == 15
    assert state.attributes["assumed_state"] is True
    assert state.attributes["travelling_time_down"] == 10
    assert state.attributes["travelling_time_up"] == 20
    assert "extra_travelling_time_down" not in state.attributes
    entry = er.async_get(hass).async_get(COVER)
    assert entry is not None and entry.unique_id == "test_cover"


async def test_open_until_open(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=0)
    await call(hass, SERVICE_OPEN_COVER)
    assert relays(hass) == OPENING
    assert cover_state(hass) == CoverState.OPENING
    await tick(hass, freezer, 10)
    assert position(hass) == 50
    await tick(hass, freezer, 9)
    assert relays(hass) == OPENING
    await tick(hass, freezer, 2)
    assert relays(hass) == OFF
    assert cover_state(hass) == CoverState.OPEN
    assert position(hass) == 100


async def test_extra_time_does_not_block(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await async_setup(hass, position=30, extra_travelling_time_down=5)
    await call(hass, SERVICE_CLOSE_COVER)
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 3.5)
    assert cover_state(hass) == CoverState.CLOSED
    assert position(hass) == 0
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 3.5)
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 1.5)
    assert relays(hass) == OFF
    assert "blocking call" not in caplog.text


async def test_command_during_extra_time_cancels_its_stop(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=30, extra_travelling_time_down=5)
    await call(hass, SERVICE_CLOSE_COVER)
    await tick(hass, freezer, 4)
    await call(hass, SERVICE_OPEN_COVER)
    assert relays(hass) == OPENING
    # The close would have ended at 8 s; it must not stop the opening.
    await tick(hass, freezer, 5)
    assert relays(hass) == OPENING
    assert position(hass) == 25
    await tick(hass, freezer, 16)
    assert relays(hass) == OFF
    assert position(hass) == 100


async def test_reversing_pauses_with_both_relays_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=50, reverse_delay=1.5)
    await call(hass, SERVICE_CLOSE_COVER)
    await tick(hass, freezer, 2)
    seen = []

    async def fake_pause(self: CoverTimeBased, seconds: float) -> None:
        seen.append((seconds, relays(hass), self.current_cover_position))

    with patch.object(CoverTimeBased, "_async_pause", fake_pause):
        await call(hass, SERVICE_OPEN_COVER)
    assert seen == [(1.5, OFF, 30)]
    assert relays(hass) == OPENING
    await call(hass, SERVICE_STOP_COVER)


async def test_other_relay_off_before_switching_on(hass: HomeAssistant) -> None:
    await async_setup(hass, position=50)
    await hass.services.async_call(
        "input_boolean", "turn_on", {ATTR_ENTITY_ID: DOWN}, blocking=True
    )
    events: list[tuple[str, str]] = []

    @callback
    def record(event: Event) -> None:
        if event.data["entity_id"] in (UP, DOWN):
            events.append((event.data["entity_id"], event.data["new_state"].state))

    hass.bus.async_listen("state_changed", record)
    await call(hass, SERVICE_OPEN_COVER)
    assert events == [(DOWN, STATE_OFF), (UP, STATE_ON)]
    await call(hass, SERVICE_STOP_COVER)


async def test_full_travel_at_ends(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(
        hass, position=90, full_travel_at_ends=True, extra_travelling_time_up=2
    )
    await call(hass, SERVICE_OPEN_COVER)
    await tick(hass, freezer, 3)
    assert cover_state(hass) == CoverState.OPEN
    assert relays(hass) == OPENING
    # Full travel up (20 s) plus the extra time (2 s).
    await tick(hass, freezer, 18)
    assert relays(hass) == OPENING
    await tick(hass, freezer, 2)
    assert relays(hass) == OFF


async def test_full_travel_when_already_at_the_end(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(
        hass, position=0, full_travel_at_ends=True, extra_travelling_time_down=5
    )
    await call(hass, SERVICE_CLOSE_COVER)
    assert relays(hass) == CLOSING
    assert cover_state(hass) == CoverState.CLOSED
    await tick(hass, freezer, 13.5)
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 2)
    assert relays(hass) == OFF


async def test_already_at_the_end_does_nothing_by_default(hass: HomeAssistant) -> None:
    await async_setup(hass, position=100)
    await call(hass, SERVICE_OPEN_COVER)
    assert relays(hass) == OFF


async def test_set_position(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=100)
    await call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 5)
    assert relays(hass) == CLOSING
    await tick(hass, freezer, 1.5)
    assert relays(hass) == OFF
    assert position(hass) == 40


async def test_stop(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await async_setup(hass, position=0)
    await call(hass, SERVICE_OPEN_COVER)
    await tick(hass, freezer, 5)
    await call(hass, SERVICE_STOP_COVER)
    assert relays(hass) == OFF
    assert position(hass) == 25
    await tick(hass, freezer, 30)
    assert relays(hass) == OFF
    assert position(hass) == 25


async def test_restore_from_state_only(hass: HomeAssistant) -> None:
    await async_setup(hass, restore=State(COVER, CoverState.OPEN))
    assert position(hass) == 100


async def test_set_known_position(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=0)
    await hass.services.async_call(
        "cover_time_based",
        "set_known_position",
        {ATTR_ENTITY_ID: COVER, "position": 60},
        blocking=True,
    )
    assert position(hass) == 60
    assert relays(hass) == OFF
    await call(hass, SERVICE_OPEN_COVER)
    await tick(hass, freezer, 2)
    await hass.services.async_call(
        "cover_time_based",
        "set_known_position",
        {ATTR_ENTITY_ID: COVER, "position": 80},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert relays(hass) == OFF
    assert position(hass) == 80


async def test_unknown_position(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass)
    with pytest.raises(HomeAssistantError):
        await call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 50})
    assert relays(hass) == OFF
    await call(hass, SERVICE_OPEN_COVER)
    await tick(hass, freezer, 19)
    assert relays(hass) == OPENING
    await tick(hass, freezer, 2)
    assert relays(hass) == OFF
    assert position(hass) == 100


async def test_about_one_state_write_per_second(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await async_setup(hass, position=0)
    changes: list[Event] = []

    @callback
    def record(event: Event) -> None:
        if event.data["entity_id"] == COVER:
            changes.append(event)

    hass.bus.async_listen("state_changed", record)
    await call(hass, SERVICE_OPEN_COVER)
    for _ in range(25):
        await tick(hass, freezer, 1)
    assert cover_state(hass) == CoverState.OPEN
    assert len(changes) <= 23


async def test_old_configuration_still_valid(hass: HomeAssistant) -> None:
    await async_setup(hass, position=0, aliases=["test_cover"], travelling_time_down=16)
    assert hass.states.get(COVER).attributes["travelling_time_down"] == 16


async def test_missing_relay_rejected(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"up": {}, "down": {}}}
    )
    await async_setup_component(
        hass,
        COVER_DOMAIN,
        {
            COVER_DOMAIN: {
                "platform": "cover_time_based",
                "devices": {"test_cover": {"open_switch_entity_id": UP}},
            }
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(COVER) is None
    assert "close_switch_entity_id" in caplog.text


async def test_several_platform_entries_share_the_service(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"up": {}, "down": {}}}
    )
    assert await async_setup_component(
        hass,
        COVER_DOMAIN,
        {
            COVER_DOMAIN: [
                {"platform": "cover_time_based", "devices": {"a": device(name="A")}},
                {"platform": "cover_time_based", "devices": {"b": device(name="B")}},
            ]
        },
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        "cover_time_based",
        "set_known_position",
        {ATTR_ENTITY_ID: ["cover.a", "cover.b"], "position": 30},
        blocking=True,
    )
    assert hass.states.get("cover.a").attributes[ATTR_CURRENT_POSITION] == 30
    assert hass.states.get("cover.b").attributes[ATTR_CURRENT_POSITION] == 30
