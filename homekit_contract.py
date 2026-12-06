"""State and command projection for a dedicated Vector Apple Home accessory.

This module neither registers a HomeKit accessory nor creates a pairing.
"""
from dataclasses import dataclass
from math import ceil

_TARGET_MODES = {0: "manual", 1: "smart"}


@dataclass(frozen=True)
class FanProjection:
    active: bool | None
    rotation_percent: int | None
    target_mode: int | None
    passive: bool | None


def project(power, speed, mode, stepper):
    """Translate fresh Vector telemetry; do not make passive airing sound active."""
    target = next((key for key, value in _TARGET_MODES.items() if value == mode), None)
    if power == "off":
        return FanProjection(False, 0, target, False)
    if power != "on":
        return FanProjection(None, None, None, None)
    valid_speed = type(speed) is int and 0 <= speed <= 7
    passive = None
    if mode in ("manual", "smart") and valid_speed and type(stepper) is int and 0 <= stepper <= 3:
        passive = mode == "manual" and speed == 0 and stepper == 1
    return FanProjection(speed > 0 if valid_speed else None,
                         ceil(speed * 100 / 7) if valid_speed else None,
                         target, passive)


def target_mode_action(value):
    """Manual must be explicit; never substitute a power/speed command."""
    if type(value) is not int or value not in _TARGET_MODES:
        raise ValueError("Unsupported Apple Home fan mode")
    return "fan.set_preset_mode", {"preset_mode": _TARGET_MODES[value]}


def passive_action(enabled):
    if type(enabled) is not bool:
        raise ValueError("Expected boolean passive control")
    return ("switch.turn_on" if enabled else "switch.turn_off"), {}
