"""Probe for disposable HA and Mosquitto with a synthetic Vector only."""
import asyncio
import json
import logging
from pathlib import Path

from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

LOG = logging.getLogger(__name__)
CFG = Path("/config")
TOPIC = "device/lab_vector/vector/mode"
COMMAND = "server/lab_vector/vector/mode"


async def eventually(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(.05)


async def run(hass):
    fields = {"on_off": "off", "mode": "manual", "speed": 0, "stepper": 3}
    seen = []

    async def simulator(message):
        values = json.loads(message.payload)["capabilities"]
        seen.append(values)
        fields.update(values)
        fields["stepper"] = 1 if fields["on_off"] == "on" else 3
        await mqtt.async_publish(hass, TOPIC, json.dumps({"capabilities": fields}),
                                qos=0, retain=False)

    def marker(name):
        (CFG / name).touch()

    async with asyncio.timeout(65):
        await eventually(lambda: mqtt.is_connected(hass))
        unsubscribe = await mqtt.async_subscribe(hass, COMMAND, simulator, qos=0)
        flow = hass.config_entries.flow
        devices = dr.async_get(hass)
        legacy = devices.async_get_or_create(
            config_entry_id=hass.config_entries.async_entries("mqtt")[0].entry_id,
            identifiers={("mqtt", "lab_vector")}, name="Old MQTT test device",
        )
        initial = await flow.async_init("vakio_vector", context={"source": "user"})
        assert initial["type"] is FlowResultType.FORM
        bad = await flow.async_configure(initial["flow_id"], {"topic": "bad/+/#"})
        assert bad["errors"] == {"topic": "invalid_topic"}, bad
        marker("PASS_invalid_topic")
        blocked = await flow.async_configure(initial["flow_id"], {"topic": "lab_vector"})
        assert blocked["errors"] == {"base": "legacy_exists"}, blocked
        marker("PASS_legacy_block")
        devices.async_remove_device(legacy.id)
        good = await flow.async_configure(initial["flow_id"], {"topic": "lab_vector"})
        assert good["type"] is FlowResultType.CREATE_ENTRY, good
        entry = good["result"]
        registry = er.async_get(hass)
        await eventually(lambda: registry.async_get_entity_id("fan", "vakio_vector", "lab_vector:fan"))
        fan = registry.async_get_entity_id("fan", "vakio_vector", "lab_vector:fan")
        passive = registry.async_get_entity_id("switch", "vakio_vector", "lab_vector:passive")
        assert passive
        assert registry.async_get(fan).device_id == registry.async_get(passive).device_id
        await eventually(lambda: hass.states.is_state(fan, "off"))
        assert seen == [{}], seen
        marker("PASS_install_read_same_device")

        dupe = await flow.async_init("vakio_vector", context={"source": "user"},
                                     data={"topic": "lab_vector"})
        assert dupe["type"] is FlowResultType.ABORT and dupe["reason"] == "already_configured", dupe
        marker("PASS_duplicate_topic")

        await hass.services.async_call("switch", "turn_on", {"entity_id": passive}, blocking=True)
        assert seen[-1] == {"on_off": "on", "mode": "manual", "speed": 0}
        await eventually(lambda: hass.states.is_state(passive, "on"))
        assert hass.states.get(fan).attributes["percentage"] == 0
        await hass.services.async_call("fan", "set_percentage",
                                       {"entity_id": fan, "percentage": 100}, blocking=True)
        await eventually(lambda: hass.states.get(fan).attributes.get("percentage") == 100)
        assert seen[-1] == {"speed": 7}
        await eventually(lambda: hass.states.is_state(passive, "off"))
        marker("PASS_controls")

        assert await hass.config_entries.async_unload(entry.entry_id)
        await eventually(lambda: not entry.runtime_data.state.online(now=__import__("time").monotonic(),
                                                                      max_age=90)
                         if hasattr(entry, "runtime_data") else True)
        unsubscribe()
        marker("PASS_unload")
    marker("ALL_PASS")


async def async_setup(hass, config):
    async def started(event):
        try:
            await run(hass)
        except Exception:
            LOG.exception("Vector native acceptance failed")
            (CFG / "FAIL").touch()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)
    return True
