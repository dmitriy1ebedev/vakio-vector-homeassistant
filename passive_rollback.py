"""Plan and verify a single passive-damper acceptance rollback.

This module schedules no work and issues no production commands by itself.
The caller supplies fresh observations and a bounded MQTT write.
"""
from dataclasses import dataclass

_FIELDS = ("on_off", "mode", "speed", "stepper", "heater_state", "blow")


class UnsafeRollback(RuntimeError):
    """The snapshot or the current session is not safe to change."""


@dataclass(frozen=True)
class Snapshot:
    epoch: int
    on_off: str
    mode: str
    speed: int
    stepper: int
    heater_state: str
    blow: str


@dataclass(frozen=True)
class RestoreResult:
    steps: int
    unverified: tuple[str, ...]

    @property
    def confirmed(self):
        return not self.unverified


def validate_baseline(s):
    """Reject missing, moving or actively heated/boosted starting points."""
    if type(s.epoch) is not int or s.epoch < 0:
        raise UnsafeRollback("missing MQTT epoch")
    if s.on_off not in ("on", "off") or s.mode not in ("smart", "manual"):
        raise UnsafeRollback("missing power or mode")
    if type(s.speed) is not int or not 0 <= s.speed <= 7:
        raise UnsafeRollback("missing speed")
    if type(s.stepper) is not int or s.stepper != (1 if s.on_off == "on" else 3):
        raise UnsafeRollback("damper is moving or not in an expected stable position")
    if s.on_off == "on" and s.speed == 0:
        raise UnsafeRollback("already in zero-blower state; opening cannot be verified from here")
    if s.heater_state != "off" or s.blow != "off":
        raise UnsafeRollback("heat and boost must be confirmed off")


def _differences(original, observed):
    return tuple(k for k in _FIELDS if getattr(original, k) != getattr(observed, k)
                 or type(getattr(original, k)) is not type(getattr(observed, k)))


def _require_same_trial(original, observed):
    if observed.epoch != original.epoch:
        raise UnsafeRollback("MQTT epoch changed; do not replay writes")
    if (observed.heater_state, observed.blow) != ("off", "off"):
        raise UnsafeRollback("unrelated device settings changed; stop and inspect")


def _admissible_before_restore(original, observed):
    if not _differences(original, observed):
        return
    if (observed.on_off == "on" and observed.mode == "manual" and type(observed.speed) is int
            and observed.speed == 0 and type(observed.stepper) is int and observed.stepper in (0, 1)):
        return
    raise UnsafeRollback("reported state is not the baseline or the scoped passive trial")


async def restore_passive(original, *, read, write):
    """Restore a bounded passive-only trial, then read all fields anew.

    read() returns a fresh Snapshot, not cached values. write() sends a
    single capabilities dictionary, and may raise TimeoutError if its reply
    is lost. After that error a read can confirm the result; no write repeats.
    """
    validate_baseline(original)
    current = await read()
    _require_same_trial(original, current)
    _admissible_before_restore(original, current)
    writes = 0

    async def apply(fields, verified):
        nonlocal current, writes
        writes += 1
        try:
            await write(fields)
        except TimeoutError:
            pass  # response lost is not evidence that the command failed
        current = await read()
        _require_same_trial(original, current)
        return all(getattr(current, k) == v and type(getattr(current, k)) is type(v)
                   for k, v in verified.items())

    if not _differences(original, current):
        return RestoreResult(0, ())
    if original.on_off == "off":
        if not await apply({"on_off": "off"}, {"on_off": "off", "stepper": 3}):
            return RestoreResult(writes, _differences(original, current))
        if current.mode != original.mode:
            if not await apply({"mode": original.mode}, {"on_off": "off", "mode": original.mode, "stepper": 3}):
                return RestoreResult(writes, _differences(original, current))
        if current.speed != original.speed and original.speed > 0:
            if not await apply({"speed": original.speed},
                               {"on_off": "off", "mode": original.mode, "speed": original.speed, "stepper": 3}):
                return RestoreResult(writes, _differences(original, current))
    else:
        if not await apply({"on_off": "on", "mode": "manual", "speed": original.speed},
                           {"on_off": "on", "mode": "manual", "speed": original.speed, "stepper": 1}):
            return RestoreResult(writes, _differences(original, current))
        if original.mode == "smart":
            if not await apply({"mode": "smart"}, {"on_off": "on", "mode": "smart", "stepper": 1}):
                return RestoreResult(writes, _differences(original, current))
    # Acknowledging a subset is not enough. Compare the separately retrieved,
    # full state with the original values including damper, heater and boost.
    confirmed_sample = await read()
    _require_same_trial(original, confirmed_sample)
    return RestoreResult(writes, _differences(original, confirmed_sample))
