import asyncio,json,logging
from pathlib import Path
from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.helpers import entity_registry as er
root=Path("/config")
def step(name):
    (root/name).touch()
async def wait(fn,t=80):
    async with asyncio.timeout(t):
        while not fn(): await asyncio.sleep(.1)
async def run(hass):
    assert not mqtt.is_connected(hass)
    step("PASS_HA_STARTED_BEFORE_BROKER")
    await wait(lambda:mqtt.is_connected(hass))
    step("PASS_HA_MQTT_CONNECTED")
    entries=hass.config_entries.async_entries("vakio_vector")
    assert len(entries)==1
    entry=entries[0]
    reg=er.async_get(hass)
    fan=reg.async_get_entity_id("fan","vakio_vector","lab_vector:fan")
    await wait(lambda:fan and hass.states.get(fan))
    raw=await hass.async_add_executor_job((root/"expected.json").read_text)
    assert json.loads(raw)==[entry.entry_id,fan,reg.async_get(fan).device_id,sorted(x.entity_id for x in reg.entities.values() if x.config_entry_id==entry.entry_id)]
    step("PASS_STABLE_IDS")
    await wait(lambda:hass.states.get(fan).attributes.get("percentage")==43)
    step("PASS_FRESH_STATE")
    await hass.services.async_call("fan","set_percentage",{"entity_id":fan,"percentage":100},blocking=True)
    await wait(lambda:hass.states.get(fan).attributes.get("percentage")==100,10)
    step("PASS_NEW_COMMAND")
async def async_setup(hass,config):
    async def start(event):
        try: await run(hass)
        except Exception:
            logging.getLogger(__name__).exception("Cold start evidence test failed")
            step("FAIL")
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED,start)
    return True
