"""Use the verified passive rollback planner with real HA/MQTT on an isolated broker."""
import asyncio
import json
import logging
from pathlib import Path
from time import monotonic

from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED

from custom_components.vakio_vector.vector_ha_mqtt import async_bind
from passive_rollback import Snapshot, restore_passive, validate_baseline

LOG = logging.getLogger(__name__)
CFG = Path("/config")
TOPIC = "device/lab_vector/vector/mode"
COMMAND = "server/lab_vector/vector/mode"
PASSIVE = {"on_off": "on", "mode": "manual", "speed": 0}


async def eventually(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(.075)


async def run(hass):
    fields = {"on_off":"off", "mode":"smart", "speed":2, "stepper":3, "blow":"off"}
    settings = {"heater_state":"off"}
    writes = []
    fault_closed = False

    async def report():
        await mqtt.async_publish(hass, TOPIC, json.dumps({"capabilities":fields,"settings":settings}),
                                qos=0, retain=False)

    async def simulator(message):
        body = json.loads(message.payload)["capabilities"]
        if body:
            writes.append(dict(body))
            fields.update(body)
            if "on_off" in body:
                fields["stepper"] = 1 if fields["on_off"] == "on" or fault_closed else 3
        await report()

    async with asyncio.timeout(45):
        await eventually(lambda: mqtt.is_connected(hass))
        unsub = await mqtt.async_subscribe(hass, COMMAND, simulator, qos=0)
        vector, close = await async_bind(hass, "lab_vector")
        try:
            # Use the normal startup poll and wait for its response before
            # testing any actuator: subscribe registration is not wire readiness.
            await eventually(lambda: vector.link_diagnostics()["phase"] == "ready")
            await eventually(lambda: not vector.request_in_progress)
            async def read():
                started = monotonic()
                await vector.refresh()
                readings = {}
                for group, keys in (("capabilities", tuple(fields)), ("settings", tuple(settings))):
                    for key in keys:
                        value = vector.state.latest(group, key)
                        assert value is not None and value.received_at > started and value.epoch == vector.state.epoch
                        assert not value.retained
                        readings[key] = value.value
                return Snapshot(epoch=vector.state.epoch, **readings)

            async def write(values):
                await vector.command({"capabilities":values})

            for initial_on in (False, True):
                fields.update(on_off=("on" if initial_on else "off"),
                              mode="smart",speed=2,stepper=(1 if initial_on else 3))
                original = await read()
                validate_baseline(original)
                await write(PASSIVE)
                index = len(writes)
                result = await restore_passive(original, read=read, write=write)
                assert result.confirmed and await read() == original
                if initial_on:
                    assert writes[index:] == [{"on_off":"on","mode":"manual","speed":2}, {"mode":"smart"}]
                    (CFG / "PASS_smart_state_restored").touch()
                else:
                    assert writes[index:] == [{"on_off":"off"},{"mode":"smart"},{"speed":2}]
                    (CFG / "PASS_off_state_restored_without_starting_blower").touch()

            fields.update(on_off="off",mode="smart",speed=2,stepper=3)
            original = await read()
            await write(PASSIVE)
            index = len(writes)
            fault_closed = True
            broken = await restore_passive(original, read=read, write=write)
            assert not broken.confirmed and "stepper" in broken.unverified
            assert writes[index:] == [{"on_off":"off"}]
            (CFG / "PASS_missing_damper_confirmation_not_false_success").touch()
        finally:
            close()
            unsub()
    (CFG / "ALL_PASS").touch()


async def async_setup(hass, config):
    async def started(event):
        try:
            await run(hass)
        except Exception:
            LOG.exception("Vector passive rollback acceptance failed")
            (CFG / "FAIL").touch()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)
    return True
