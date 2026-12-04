"""Tests for the travel calculator."""

import pytest

from custom_components.cover_time_based.travelcalculator import (
    TravelCalculator,
    TravelDirection,
)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def tc(clock: Clock) -> TravelCalculator:
    return TravelCalculator(travel_time_down=10, travel_time_up=20, clock=clock)


def test_unknown_until_set(tc: TravelCalculator) -> None:
    assert tc.current_position() is None
    tc.set_position(40)
    assert tc.current_position() == 40


def test_travel_up_at_its_own_speed(tc: TravelCalculator, clock: Clock) -> None:
    tc.set_position(0)
    assert tc.start_travel(100) == 20
    assert tc.direction is TravelDirection.UP
    clock.now += 5
    assert tc.current_position() == 25
    assert tc.time_to_target() == 15
    clock.now += 30
    assert tc.current_position() == 100
    assert tc.position_reached()


def test_travel_down_and_stop(tc: TravelCalculator, clock: Clock) -> None:
    tc.set_position(100)
    assert tc.start_travel(40) == 6
    clock.now += 3
    tc.stop()
    assert tc.current_position() == 70
    assert tc.direction is TravelDirection.STOPPED
    clock.now += 10
    assert tc.current_position() == 70


def test_unknown_position_assumes_far_end(tc: TravelCalculator) -> None:
    assert tc.start_travel(100) == 20
    tc.set_position(None)
    assert tc.start_travel(0) == 10


def test_same_position_is_no_travel(tc: TravelCalculator) -> None:
    tc.set_position(30)
    assert tc.start_travel(30) == 0
    assert tc.direction is TravelDirection.STOPPED
    assert tc.position_reached()


def test_positions_are_clamped(tc: TravelCalculator) -> None:
    tc.set_position(150)
    assert tc.current_position() == 100
    assert tc.start_travel(-20) == 10
