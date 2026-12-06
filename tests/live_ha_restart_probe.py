"""Clean install and restart contract for a disposable HA and MQTT broker."""
import asyncio
import json
from pathlib import Path

from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

ROOT = Path("/config")
TOPIC = "device/lab_vector/vector/mode"
COMMAND = "server/lab_vector/vector/mode"


async def eventually(predicate, seconds=20):
    async with asyncio.timeout(seconds):
        while not predicate():
            await asyncio.sleep(.05)


async def run(hass):
    await eventually(lambda: mqtt.is_connected(hass))
    entries = hass.config_entries.async_entries("vakio_vector")
    expected = ROOT / "expected.json"
    restart = await hass.async_add_executor_job(expected.exists)
    assert len(entries) == int(restart)
    observed = []
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    release = asyncio.Event()

    async def sim(message):
        obj = json.loads(message.payload)
        observed.append(obj)
        assert obj in ({"capabilities": {}}, {"capabilities": {"speed": 7}}), obj
        if obj == {"capabilities": {}}:
            await release.wait()
        speed = obj["capabilities"].get("speed", 3 if restart else 0)
        payload = {"capabilities": {"on_off": "on" if speed else "off",
                    "mode": "manual", "speed": speed, "stepper": 1 if speed else 3}}
        await mqtt.async_publish(hass, TOPIC, json.dumps(payload), qos=0, retain=False)

    await mqtt.async_subscribe(hass, COMMAND, sim, qos=0)
    if not restart:
        release.set()
        flow = await hass.config_entries.flow.async_init("vakio_vector", context={"source": "user"})
        res = await hass.config_entries.flow.async_configure(flow["flow_id"], {"topic": "lab_vector"})
        assert res["type"] is FlowResultType.CREATE_ENTRY, res
        entry = res["result"]
    else:
        entry = entries[0]

    def fan_id():
        return registry.async_get_entity_id("fan", "vakio_vector", "lab_vector:fan")
    await eventually(lambda: fan_id() and hass.states.get(fan_id()))
    fan = fan_id()
    device = registry.async_get(fan).device_id
    assert devices.async_get(device)
    identity = [entry.entry_id, fan, device, sorted(x.entity_id for x in registry.entities.values()
                 if x.config_entry_id == entry.entry_id)]
    assert len(identity[3]) == 12

    if not restart:
        await eventually(lambda: hass.states.is_state(fan, "off"))
        await hass.services.async_call("fan", "set_percentage",
                                       {"entity_id": fan, "percentage": 100}, blocking=True)
        await eventually(lambda: hass.states.get(fan).attributes.get("percentage") == 100)
        assert observed == [{"capabilities": {}}, {"capabilities": {"speed": 7}}], observed
        stale = {"capabilities": {"on_off": "on", "mode": "manual", "speed": 7, "stepper": 1}}
        await mqtt.async_publish(hass, TOPIC, json.dumps(stale), qos=1, retain=True)
        await hass.async_add_executor_job(expected.write_text, json.dumps(identity))
        (ROOT / "PASS_INSTALL").touch()
    else:
        assert identity == json.loads(await hass.async_add_executor_job(expected.read_text))
        assert hass.states.is_state(fan, "unavailable")
        await asyncio.sleep(.4)
        assert hass.states.is_state(fan, "unavailable")
        (ROOT / "PASS_REJECT_STALE").touch()
        release.set()
        await eventually(lambda: hass.states.get(fan).attributes.get("percentage") == 43)
        assert observed and all(x == {"capabilities": {}} for x in observed), observed
        (ROOT / "PASS_RESTART_READ_ONLY").touch()
        before = len(observed)
        await hass.services.async_call("fan", "set_percentage",
                                       {"entity_id": fan, "percentage": 100}, blocking=True)
        await eventually(lambda: hass.states.get(fan).attributes.get("percentage") == 100)
        assert observed[before:] == [{"capabilities": {"speed": 7}}], observed
        (ROOT / "PASS_FIRST_NEW_COMMAND").touch()


async def async_setup(hass, config):
    async def start(event):
        try:
            await run(hass)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Vector restart probe failed")
            (ROOT / "FAIL").touch()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, start)
    return True
