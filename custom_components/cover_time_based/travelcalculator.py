"""Estimate the position of a cover from how long it has been moving.

Positions follow Home Assistant: 0 is fully closed and 100 is fully open.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
import time

POSITION_CLOSED = 0.0
POSITION_OPEN = 100.0


class TravelDirection(Enum):
    """Direction in which a cover moves."""

    STOPPED = "stopped"
    UP = "up"
    DOWN = "down"


def _clamp(position: float) -> float:
    return min(POSITION_OPEN, max(POSITION_CLOSED, float(position)))


class TravelCalculator:
    """Track a cover that moves at constant speed in each direction."""

    def __init__(
        self,
        travel_time_down: float,
        travel_time_up: float,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Set the seconds a full travel takes in each direction."""
        self.travel_time_down = travel_time_down
        self.travel_time_up = travel_time_up
        self._clock = clock
        self._position: float | None = None
        self._start_position = 0.0
        self._start_time = 0.0
        self._target = 0.0
        self.direction = TravelDirection.STOPPED

    def _now(self) -> float:
        # Looked up on every call so tests can freeze time.monotonic.
        return self._clock() if self._clock else time.monotonic()

    def travel_time(self, direction: TravelDirection) -> float:
        """Return the seconds a full travel takes in a direction."""
        return (
            self.travel_time_up
            if direction is TravelDirection.UP
            else self.travel_time_down
        )

    def set_position(self, position: float | None) -> None:
        """Set a known position, or None if unknown, and stop tracking."""
        self._position = None if position is None else _clamp(position)
        self.direction = TravelDirection.STOPPED

    def current_position(self) -> float | None:
        """Return the estimated position, or None if it is unknown."""
        if self.direction is TravelDirection.STOPPED:
            return self._position
        elapsed = max(0.0, self._now() - self._start_time)
        if self.direction is TravelDirection.UP:
            return min(
                self._target,
                self._start_position + elapsed * 100 / self.travel_time_up,
            )
        return max(
            self._target,
            self._start_position - elapsed * 100 / self.travel_time_down,
        )

    def start_travel(self, target: float) -> float:
        """Start moving towards target and return the seconds it will take.

        If the position is unknown, the cover is assumed to start at the far
        end, so the estimate covers the whole travel.
        """
        target = _clamp(target)
        current = self.current_position()
        if current is None:
            current = POSITION_CLOSED if target >= 50 else POSITION_OPEN
        if target == current:
            self.set_position(current)
            return 0.0
        self.direction = (
            TravelDirection.UP if target > current else TravelDirection.DOWN
        )
        self._start_position = current
        self._start_time = self._now()
        self._target = target
        return self.time_to_target()

    def stop(self) -> None:
        """Stop at the current estimated position."""
        self.set_position(self.current_position())

    def time_to_target(self) -> float:
        """Return the seconds left until the target is reached."""
        current = self.current_position()
        if self.direction is TravelDirection.STOPPED or current is None:
            return 0.0
        return abs(self._target - current) * self.travel_time(self.direction) / 100

    def position_reached(self) -> bool:
        """Return True when not moving or once the target has been reached."""
        return (
            self.direction is TravelDirection.STOPPED
            or self.current_position() == self._target
        )
