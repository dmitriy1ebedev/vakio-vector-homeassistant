"""Bounded Vector MQTT request/telemetry transactions on the HA event loop."""
from __future__ import annotations

import asyncio
import json
import re
from time import monotonic

from .const import MAX_AGE
from .vector_protocol import PacketError, VectorState, decode_packet

def valid_topic(topic: object) -> bool:
    return isinstance(topic, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic) is not None


_PASSIVE = {"capabilities": {"on_off": "on", "mode": "manual", "speed": 0}}


class VectorUnavailable(RuntimeError):
    """No current subscription or no evidence that the unit is online."""


class VectorBusy(RuntimeError):
    """Another request is pending; commands are never queued for replay."""


class VectorMqtt:
    def __init__(self, topic, publish, *, clock=monotonic):
        if not valid_topic(topic):
            raise ValueError("invalid single-level Vector MQTT topic")
        self.up = f"device/{topic}/vector/mode"
        self.down = f"server/{topic}/vector/mode"
        self.state = VectorState()
        self._clock = clock
        self._publish = publish
        self._connected = False
        self._busy = False
        self._command_active = False
        self._idle = asyncio.Event()
        self._idle.set()
        self._pending = None
        self._connected_at = 0
        self._listeners = set()
        self._subscribing = False
        self._last_live_packet = None
        self._last_command_ms = None
        self._stats = dict.fromkeys((
            "subscription_errors", "ignored_packets", "invalid_packets", "live_packets",
            "read_confirmed", "read_timeouts", "read_unconfirmed",
            "command_confirmed", "command_timeouts", "command_unconfirmed", "command_confirmed_by_refresh",
        ), 0)

    def listen(self, callback):
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def notify(self):
        for callback in tuple(self._listeners):
            callback()

    @property
    def request_in_progress(self):
        return self._busy

    def link_diagnostics(self):
        """Return state/ages and fixed counters only, never topics or payloads."""
        now = self._clock()
        power = self.state.latest("capabilities", "on_off")
        live_power = power is not None and not power.retained and power.epoch == self.state.epoch
        if not self._connected:
            phase = "subscribing" if self._subscribing else "mqtt_disconnected"
        elif not live_power:
            phase = "awaiting_device_state"
        elif not self.state.online(now=now, max_age=MAX_AGE):
            phase = "device_state_stale"
        else:
            phase = "ready"
        return {
            "phase": phase,
            "epoch": self.state.epoch,
            "last_live_packet_age_s": round(max(0, now - self._last_live_packet), 1)
            if self._last_live_packet is not None else None,
            "last_live_power_age_s": round(max(0, now - power.received_at), 1) if live_power else None,
            "last_confirmed_command_ms": self._last_command_ms,
            "request_in_progress": self._busy,
            "counters": dict(self._stats),
        }

    def subscription_failed(self, epoch):
        if epoch == self.state.epoch and self._subscribing:
            self._stats["subscription_errors"] += 1

    def connection(self, connected, *, subscribing=False):
        """Begin a new epoch; return its token for the MQTT callback."""
        self._connected = connected
        self._subscribing = subscribing and not connected
        self._last_live_packet = None
        self._connected_at = self._clock()
        epoch = self.state.new_epoch()
        if self._pending is not None:
            future = self._pending[0]
            if not future.done():
                future.set_result(False)
        self.notify()
        return epoch

    def connection_ready(self, epoch):
        if epoch == self.state.epoch:
            self._connected = True
            self._subscribing = False

    def receive(self, message, epoch):
        if (not self._connected or epoch != self.state.epoch or
                message.topic != self.up or
                (not message.retain and not
                 self._connected_at <= message.timestamp <= self._clock())):
            self._stats["ignored_packets"] += 1
            return
        try:
            updates = self.state.ingest(message.payload, received_at=message.timestamp,
                              retained=message.retain, epoch=epoch)
        except PacketError:
            self._stats["invalid_packets"] += 1
            return
        if updates:
            if not message.retain:
                self._stats["live_packets"] += 1
                self._last_live_packet = max(self._last_live_packet or 0, message.timestamp)
            self.notify()
        if message.retain or self._pending is None:
            return
        future, started, expected = self._pending
        if future.done():
            return
        for (group, field), value in expected.items():
            item = self.state.latest(group, field)
            if (item is None or item.retained or item.epoch != epoch or
                    item.received_at <= started or
                    (value is not None and item.value != value)):
                return
        future.set_result(True)

    async def refresh(self):
        """Read power state with a bounded wait; no output state is changed."""
        if self._command_active:
            raise VectorBusy("user command has priority over background refresh")
        await self._exchange({"capabilities": {}}, {("capabilities", "on_off"): None}, kind="read")

    async def command(self, groups):
        if not self.state.online(now=self._clock(), max_age=MAX_AGE):
            raise VectorUnavailable("Vector has not reported recent power state")
        payload = json.dumps(groups, separators=(",", ":"), allow_nan=False)
        valid = decode_packet(payload)
        if not valid or valid != groups:
            raise ValueError("unsupported Vector command fields")
        expected = {(group, name): value for group, fields in valid.items()
                    for name, value in fields.items()}
        if expected.keys() & {("capabilities", "stepper"), ("settings", "sens_co2")}:
            raise ValueError("read-only Vector field")
        passive = expected.get(("capabilities", "speed")) == 0
        if passive:
            if valid != _PASSIVE:
                raise ValueError("speed zero only supported as passive ventilation")
            expected["capabilities", "stepper"] = 1
        if self._command_active:
            raise VectorBusy("another Vector command is pending")
        self._command_active = True
        epoch = self.state.epoch
        try:
            if self._busy:
                # Wait only for the already-sent read. Do not mix its reply
                # with a command acknowledgement or save commands for replay.
                async with asyncio.timeout(5.5):
                    await self._idle.wait()
            if (not self._connected or self.state.epoch != epoch or
                    not self.state.online(now=self._clock(), max_age=MAX_AGE)):
                raise VectorUnavailable("Vector session changed before command was sent")
            started = self._clock()
            try:
                await self._exchange(valid, expected, kind="command")
            except TimeoutError:
                if not passive:
                    raise
                if not self._connected or self.state.epoch != epoch:
                    raise VectorUnavailable("MQTT session changed before passive readback") from None
                # A moving damper can emit only changed fields. Ask for fresh
                # state once; never resend an actuator command after a timeout.
                await self._exchange({"capabilities": {}}, expected, kind="read")
                self._stats["command_confirmed"] += 1
                self._stats["command_confirmed_by_refresh"] += 1
                self._last_command_ms = max(0, round((self._clock() - started) * 1000))
        finally:
            self._command_active = False

    async def _exchange(self, groups, expected, *, kind):
        if not self._connected:
            raise VectorUnavailable("MQTT is unavailable")
        if self._busy:
            raise VectorBusy("another Vector request is pending")
        self._busy = True
        self._idle.clear()
        epoch = self.state.epoch
        try:
            future = asyncio.get_running_loop().create_future()
            started = self._clock()
            self._pending = (future, started, expected)
            async with asyncio.timeout(5):
                # QoS 0 + non-retained: do not queue control packets for reconnect.
                await self._publish(self.down, json.dumps(groups, separators=(",", ":")),
                                    qos=0, retain=False)
                if not await future or epoch != self.state.epoch:
                    raise VectorUnavailable("MQTT session changed; command not confirmed")
            self._stats[kind + "_confirmed"] += 1
            if kind == "command":
                self._last_command_ms = max(0, round((self._clock() - started) * 1000))
        except TimeoutError:
            self._stats[kind + "_timeouts"] += 1
            raise
        except Exception:
            self._stats[kind + "_unconfirmed"] += 1
            raise
        finally:
            if self._pending is not None:
                self._pending[0].cancel()
            self._pending = None
            self._busy = False
            self._idle.set()
