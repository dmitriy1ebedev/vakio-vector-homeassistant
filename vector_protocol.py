"""Validated receive-side MQTT state for VAKIO Vector, independent of HA."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Callable

MAX_PACKET_BYTES = 16_384
Value = str | int


class PacketError(ValueError):
    """The MQTT payload is not an unambiguous supported packet."""


def _integer(lower: int, upper: int) -> Callable[[object], bool]:
    def valid(value: object) -> bool:
        return type(value) is int and lower <= value <= upper
    return valid


def _enum(*values: str) -> Callable[[object], bool]:
    def valid(value: object) -> bool:
        return type(value) is str and value in values
    return valid


_ON_OFF = _enum("on", "off")
_FIELDS = {
    "capabilities": {
        "on_off": _ON_OFF,
        "mode": _enum("manual", "smart"),
        "speed": _integer(0, 7),  # Zero is observed telemetry, not a generic setter.
        "heat": _integer(5, 30),
        "blow": _ON_OFF,
        "stepper": _integer(0, 3),
    },
    "settings": {
        "heater_state": _ON_OFF,
        "blow_time": _integer(1, 10),
        "disp_bright": _integer(5, 100),
        "disp_mode": _ON_OFF,
        "disp_rotate": _integer(0, 3),
        "disp_wakeup": _ON_OFF,
        "always_on": _ON_OFF,
        "sens_co2": _ON_OFF,
    },
}


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise PacketError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise PacketError("nonfinite JSON value")


def decode_packet(payload: str | bytes) -> dict[str, dict[str, Value]]:
    """Keep only contract-supported fields with valid wire values."""
    if not isinstance(payload, (str, bytes)) or len(payload) > MAX_PACKET_BYTES:
        raise PacketError("invalid payload type or length")
    try:
        wire = payload.encode("utf-8") if isinstance(payload, str) else payload
        if len(wire) > MAX_PACKET_BYTES:
            raise PacketError("payload too large")
        decoded = json.loads(wire.decode("utf-8"), object_pairs_hook=_unique_pairs,
                             parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise PacketError("invalid JSON packet") from exc
    if not isinstance(decoded, dict):
        raise PacketError("expected a JSON object")

    groups = {}
    for group, rules in _FIELDS.items():
        fields = decoded.get(group)
        if not isinstance(fields, dict):
            continue
        valid = {key: fields[key] for key, check in rules.items()
                 if key in fields and check(fields[key])}
        if valid:
            groups[group] = valid
    return groups


@dataclass(frozen=True)
class Field:
    value: Value
    received_at: float
    retained: bool
    epoch: int


def _time(value: float) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("use finite nonnegative monotonic times")


class VectorState:
    """Bounded per-field cache, retaining display snapshots across reconnect."""

    def __init__(self) -> None:
        self._epoch = 0
        self._fields: dict[tuple[str, str], Field] = {}

    @property
    def epoch(self) -> int:
        """A transport subscription must capture this token in its callback."""
        return self._epoch

    def new_epoch(self) -> int:
        """Invalidate freshness at a broker disconnect or resubscription."""
        self._epoch += 1
        return self._epoch

    def ingest(
        self, payload: str | bytes, *, received_at: float, retained: bool = False,
        epoch: int | None = None,
    ) -> int:
        """Merge a packet. Old subscription callbacks cannot refresh current state."""
        if epoch is not None and (type(epoch) is not int or epoch != self._epoch):
            return 0
        _time(received_at)
        if type(retained) is not bool:
            raise ValueError("retained must be boolean")
        updates = 0
        for group, fields in decode_packet(payload).items():
            for name, value in fields.items():
                key = group, name
                previous = self._fields.get(key)
                if previous is not None:
                    if retained and not previous.retained:
                        continue
                    if (previous.epoch == self._epoch and previous.retained == retained
                            and previous.received_at > received_at):
                        continue
                self._fields[key] = Field(value, received_at, retained, self._epoch)
                updates += 1
        return updates

    def latest(self, group: str, name: str) -> Field | None:
        """Last display snapshot; this alone must not enable an actuator."""
        return self._fields.get((group, name))

    def fresh(self, group: str, name: str, *, now: float, max_age: float) -> Field | None:
        _time(now)
        _time(max_age)
        item = self.latest(group, name)
        if (item is None or item.retained or item.epoch != self._epoch
                or not 0 <= now - item.received_at <= max_age):
            return None
        return item

    def online(self, *, now: float, max_age: float) -> bool:
        """True only for a recent live power-state report in this epoch."""
        return self.fresh("capabilities", "on_off", now=now, max_age=max_age) is not None
