"""Canonical JSON input schedule, independent of agents and platform backends.

Each segment specifies its complete held state. Omitted keys/buttons are empty;
shared inputs stay held across adjacent segments. Mouse delta is sent once at
segment start. Seconds describe monotonic wall time at normal game speed, not
simulation ticks. A sequence always releases its inputs on exit.
"""

from dataclasses import dataclass
import math
from collections.abc import Mapping

from pbench.profile import profile_value

ALLOWED_KEYS = frozenset({"w", "a", "s", "d", "space", "ctrl", "e"})
# Zoom changes the view calibration assumed by movement and aiming controls.
BUTTON_CODES = {"left": 1, "right": 3}
MAX_SEGMENTS = 1000
MAX_SEQUENCE_SECONDS = profile_value("round", "max_sequence_seconds")
MAX_MOUSE_DELTA = 32767


def _fields(value, allowed, context):
    if not isinstance(value, Mapping):
        raise TypeError(f"{context} must be an object")
    if set(value) - allowed:
        raise ValueError(f"unknown {context} fields: {set(value) - allowed}")


def _inputs(value, allowed, context):
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{context} must be an array")
    if any(not isinstance(item, str) or item not in allowed for item in value):
        raise ValueError(f"unsupported {context}; allowed: {sorted(allowed)}")
    if len(set(value)) != len(value):
        raise ValueError(f"duplicate {context}")
    return tuple(value)


@dataclass(frozen=True)
class InputSegment:
    seconds: float
    keys: tuple[str, ...] = ()
    buttons: tuple[str, ...] = ()
    mouse_delta: tuple[int, int] = (0, 0)

    def __post_init__(self):
        if (isinstance(self.seconds, bool)
                or not isinstance(self.seconds, (int, float))
                or not 0 < self.seconds <= MAX_SEQUENCE_SECONDS):
            raise ValueError(f"seconds must be finite, positive and <= {MAX_SEQUENCE_SECONDS}")
        object.__setattr__(self, "keys", _inputs(self.keys, ALLOWED_KEYS, "keys"))
        object.__setattr__(self, "buttons", _inputs(self.buttons, BUTTON_CODES, "buttons"))
        delta = self.mouse_delta
        if (not isinstance(delta, (list, tuple)) or len(delta) != 2
                or any(type(v) is not int or abs(v) > MAX_MOUSE_DELTA for v in delta)):
            raise ValueError(f"mouse_delta must be two integers within +/-{MAX_MOUSE_DELTA}")
        object.__setattr__(self, "mouse_delta", tuple(delta))

    @classmethod
    def from_value(cls, value):
        if isinstance(value, cls):
            return value
        _fields(value, {"seconds", "keys", "buttons", "mouse_delta"}, "segment")
        if "seconds" not in value:
            raise ValueError("segment.seconds is required")
        return cls(**value)


@dataclass(frozen=True)
class InputSequence:
    segments: tuple[InputSegment, ...]

    def __post_init__(self):
        if not isinstance(self.segments, (list, tuple)):
            raise TypeError("segments must be an array")
        if not 1 <= len(self.segments) <= MAX_SEGMENTS:
            raise ValueError(f"segments must contain 1..{MAX_SEGMENTS} entries")
        object.__setattr__(self, "segments", tuple(
            InputSegment.from_value(segment) for segment in self.segments
        ))
        if self.requested_seconds > MAX_SEQUENCE_SECONDS:
            raise ValueError(f"sequence exceeds {MAX_SEQUENCE_SECONDS} seconds")

    @property
    def requested_seconds(self):
        return math.fsum(segment.seconds for segment in self.segments)

    @classmethod
    def from_value(cls, value):
        if isinstance(value, cls):
            return value
        _fields(value, {"segments"}, "sequence")
        if "segments" not in value:
            raise ValueError("segments is required")
        return cls(value["segments"])
