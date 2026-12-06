"""Real HA/Mosquitto with a silent synthetic device; broker stays connected."""
import asyncio
import json
import logging
from pathlib import Path
from time import monotonic

from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.vakio_vector.const import MAX_AGE
from custom_components.vakio_vector.vector_mqtt import VectorUnavailable

LOG = logging.getLogger(__name__)
CFG = Path("/config")
TOPIC = "device/lab_vector/vector/mode"
COMMAND = "server/lab_vector/vector/mode"


async def eventually(predicate, limit=15):
    async with asyncio.timeout(limit):
        while not predicate():
            await asyncio.sleep(.075)


async def run(hass):
    fields = {"on_off": "on", "mode": "manual", "speed": 1, "stepper": 1}
    seen = []
    responding = True

    async def report():
        await mqtt.async_publish(hass, TOPIC, json.dumps({"capabilities": fields}),
                                qos=0, retain=False)

    async def simulator(message):
        obj = json.loads(message.payload)
        seen.append(obj)
        if responding:
            fields.update(obj["capabilities"])
            await report()

    def marker(name):
        (CFG / name).touch()

    async with asyncio.timeout(165):
        await eventually(lambda: mqtt.is_connected(hass))
        unsub = await mqtt.async_subscribe(hass, COMMAND, simulator, qos=0)
        flow = hass.config_entries.flow
        entry = None
        try:
            form = await flow.async_init("vakio_vector", context={"source": "user"})
            result = await flow.async_configure(form["flow_id"], {"topic": "lab_vector"})
            assert result["type"] is FlowResultType.CREATE_ENTRY, result
            entry = result["result"]
            vector = entry.runtime_data
            registry = er.async_get(hass)
            await eventually(lambda: registry.async_get_entity_id("fan", "vakio_vector", "lab_vector:fan"))
            fan = registry.async_get_entity_id("fan", "vakio_vector", "lab_vector:fan")
            await eventually(lambda: hass.states.is_state(fan, "on"))
            await eventually(lambda: not vector.request_in_progress)
            assert vector.link_diagnostics()["phase"] == "ready"
            epoch = vector.state.epoch
            before = len(seen)
            responding = False

            async def fan_speed(percentage):
                await hass.services.async_call("fan", "set_percentage",
                    {"entity_id": fan, "percentage": percentage}, blocking=True)

            try:
                await fan_speed(100)
            except HomeAssistantError:
                pass
            else:
                raise AssertionError("Silent device reported a confirmed command")
            assert vector.link_diagnostics()["counters"]["command_timeouts"] == 1
            assert seen[before:] == [{"capabilities": {"speed": 7}}]
            marker("PASS_command_rejected_without_state_reply")

            started = monotonic()
            await eventually(lambda: hass.states.is_state(fan, "unavailable"), limit=MAX_AGE + 18)
            assert mqtt.is_connected(hass) and vector.state.epoch == epoch
            assert vector.link_diagnostics()["phase"] == "device_state_stale"
            assert vector.link_diagnostics()["last_live_power_age_s"] >= MAX_AGE
            requests = [item for item in seen[before:] if item == {"capabilities": {}}]
            assert 0 < len(requests) <= 3, requests
            assert monotonic() - started <= MAX_AGE + 18
            marker("PASS_device_silent_while_broker_stays_online")

            late_before = len(seen)
            try:
                await vector.command({"capabilities": {"speed": 7}})
            except VectorUnavailable:
                pass
            else:
                raise AssertionError("Stale device accepted a command")
            assert len(seen) == late_before
            marker("PASS_stale_device_does_not_publish_control")

            responding = True
            await report()
            await eventually(lambda: hass.states.is_state(fan, "on"))
            await eventually(lambda: not vector.request_in_progress)
            assert vector.state.epoch == epoch
            assert hass.states.get(fan).attributes["percentage"] == 15
            await fan_speed(29)
            await eventually(lambda: hass.states.get(fan).attributes["percentage"] == 29)
            commands = [item for item in seen[before:] if item != {"capabilities": {}}]
            assert commands == [{"capabilities": {"speed": 7}}, {"capabilities": {"speed": 2}}]
            assert vector.link_diagnostics()["counters"]["command_confirmed"] == 1
            marker("PASS_device_return_no_replay_new_command_confirmed")
        finally:
            if entry is not None:
                await hass.config_entries.async_unload(entry.entry_id)
            unsub()
    marker("ALL_PASS")


async def async_setup(hass, config):
    async def started(event):
        try:
            await run(hass)
        except Exception:
            LOG.exception("Vector silent device acceptance failed")
            (CFG / "FAIL").touch()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)
    return True
