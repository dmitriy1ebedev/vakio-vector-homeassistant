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
    fields = {"on_off": "off", "mode": "manual", "speed": 0, "stepper": 3, "heat": 5, "blow": "off"}
    seen = []
    held_refresh = None

    async def state(group, values, *, retain=False):
        await mqtt.async_publish(hass, TOPIC, json.dumps({group: values}),
                                qos=0, retain=retain)

    async def simulator(message):
        packet = json.loads(message.payload)
        seen.append(packet)
        if "settings" in packet:
            await state("settings", packet["settings"])
            return
        if packet == {"capabilities": {}} and held_refresh is not None:
            await held_refresh.wait()
        fields.update(packet["capabilities"])
        fields["stepper"] = 1 if fields["on_off"] == "on" else 3
        await state("capabilities", fields)

    def marker(name):
        (CFG / name).touch()

    async with asyncio.timeout(65):
        await eventually(lambda: mqtt.is_connected(hass))
        unsubscribe = await mqtt.async_subscribe(hass, COMMAND, simulator, qos=0)
        await state("settings", {"heater_state": "on"}, retain=True)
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
        heater = registry.async_get_entity_id("switch", "vakio_vector", "lab_vector:heater")
        temp = registry.async_get_entity_id("number", "vakio_vector", "lab_vector:heat_target")
        assert passive and heater and temp
        assert len({registry.async_get(e).device_id for e in (fan, passive, heater, temp)}) == 1
        await eventually(lambda: hass.states.is_state(fan, "off"))
        assert seen == [{"capabilities": {}}], seen
        assert hass.states.is_state(heater, "unavailable")
        await state("settings", {"heater_state": "off"})
        await eventually(lambda: hass.states.is_state(heater, "off"))
        marker("PASS_heater_requires_live_settings")
        marker("PASS_install_read_same_device")

        dupe = await flow.async_init("vakio_vector", context={"source": "user"},
                                     data={"topic": "lab_vector"})
        assert dupe["type"] is FlowResultType.ABORT and dupe["reason"] == "already_configured", dupe
        marker("PASS_duplicate_topic")

        await hass.services.async_call("switch", "turn_on", {"entity_id": passive}, blocking=True)
        assert seen[-1] == {"capabilities": {"on_off": "on", "mode": "manual", "speed": 0}}
        await eventually(lambda: hass.states.is_state(passive, "on"))
        assert hass.states.get(fan).attributes["percentage"] == 0
        await hass.services.async_call("fan", "set_percentage",
                                       {"entity_id": fan, "percentage": 100}, blocking=True)
        await eventually(lambda: hass.states.get(fan).attributes.get("percentage") == 100)
        assert seen[-1] == {"capabilities": {"speed": 7}}
        await eventually(lambda: hass.states.is_state(passive, "off"))
        marker("PASS_controls")

        before = len(seen)
        await hass.services.async_call("number", "set_value",
                                       {"entity_id": temp, "value": 22}, blocking=True)
        assert seen[before:] == [{"capabilities": {"heat": 22}}]
        await eventually(lambda: float(hass.states.get(temp).state) == 22)
        assert hass.states.is_state(heater, "off")
        marker("PASS_setpoint_does_not_switch_heater")

        before = len(seen)
        await hass.services.async_call("switch", "turn_on", {"entity_id": heater}, blocking=True)
        await eventually(lambda: hass.states.is_state(heater, "on"))
        await hass.services.async_call("switch", "turn_off", {"entity_id": heater}, blocking=True)
        await eventually(lambda: hass.states.is_state(heater, "off"))
        assert seen[before:] == [{"settings": {"heater_state": "on"}},
                                 {"settings": {"heater_state": "off"}}]
        assert float(hass.states.get(temp).state) == 22
        assert hass.states.get(fan).attributes["percentage"] == 100
        marker("PASS_heater_does_not_change_fan_or_setpoint")

        def eid(domain, suffix):
            return registry.async_get_entity_id(domain, "vakio_vector", f"lab_vector:{suffix}")

        display = eid("select", "display_orientation")
        bright = eid("number", "display_brightness")
        duration = eid("number", "blow_time")
        boost = eid("switch", "boost")
        toggles = {
            "display_auto": "disp_mode", "display_always": "always_on",
            "display_wakeup": "disp_wakeup",
        }
        damper = eid("sensor", "damper")
        device_entities = [registry.async_get(e) for e in
                           (fan, passive, heater, temp, display, bright, duration, boost, damper,
                            *(eid("switch", x) for x in toggles))]
        assert len({r.entity_id for r in device_entities}) == 12
        before = len(seen)
        for position, expected in enumerate(("opening", "open", "closing", "closed")):
            await state("capabilities", {"stepper": position})
            await eventually(lambda: hass.states.is_state(damper, expected))
        assert len(seen) == before
        marker("PASS_reported_damper_position")
        assert len({r.device_id for r in device_entities}) == 1
        assert hass.states.is_state(display, "unavailable")
        assert hass.states.is_state(duration, "unavailable")
        await state("settings", {"disp_rotate": 0, "disp_bright": 60, "blow_time": 2,
                                 "disp_mode": "off", "always_on": "off", "disp_wakeup": "off"})
        await eventually(lambda: hass.states.is_state(display, "Portrait"))

        async def change(domain, action, entity, **values):
            await hass.services.async_call(domain, action, {"entity_id": entity, **values},
                                           blocking=True)

        before = len(seen)
        await change("select", "select_option", display, option="Landscape inverted")
        await eventually(lambda: hass.states.is_state(display, "Landscape inverted"))
        await change("number", "set_value", bright, value=80)
        await change("number", "set_value", duration, value=4)
        await eventually(lambda: float(hass.states.get(duration).state) == 4)
        for key in toggles:
            await change("switch", "turn_on", eid("switch", key))
        assert seen[before:] == [{"settings": {"disp_rotate": 3}},
                                 {"settings": {"disp_bright": 80}},
                                 {"settings": {"blow_time": 4}},
                                 *({"settings": {x: "on"}} for x in toggles.values())]
        assert hass.states.is_state(display, "Landscape inverted")
        assert hass.states.is_state(boost, "off")
        assert hass.states.is_state(heater, "off")
        assert hass.states.get(fan).attributes["percentage"] == 100
        marker("PASS_display_and_timer_are_side_effect_free")

        before = len(seen)
        await change("switch", "turn_on", boost)
        await eventually(lambda: hass.states.is_state(boost, "on"))
        await change("switch", "turn_off", boost)
        await eventually(lambda: hass.states.is_state(boost, "off"))
        assert seen[before:] == [{"capabilities": {"blow": "on"}},
                                 {"capabilities": {"blow": "off"}}]
        marker("PASS_explicit_boost_is_a_separate_command")

        from types import SimpleNamespace
        from pyhap.loader import Loader
        from homekit_accessory import VectorEntities
        from homekit_ha_binding import bind_accessory

        driver = SimpleNamespace(loader=Loader(), publish=lambda *args: None)
        home, unbind = bind_accessory(hass, driver, "Lab Vector", VectorEntities(fan, passive), aid=2)
        assert home.available and home.active.value == 1 and home.speed.value == 100
        before = len(seen)
        home.passive.client_update_value(True)
        assert home.passive.value is False
        await eventually(lambda: home.passive.value is True)
        assert (home.active.value, home.speed.value) == (0, 0)
        assert seen[before:] == [{"capabilities": {"on_off": "on", "mode": "manual", "speed": 0}}]
        marker("PASS_hap_passive_uses_native_action")

        # A physical report can change the accessory independently from a HAP command.
        fields.update(on_off="on", mode="smart", speed=7, stepper=1)
        await state("capabilities", fields)
        await eventually(lambda: home.mode.value == 1 and home.speed.value == 100)
        before = len(seen)
        home.mode.client_update_value(0)
        assert home.mode.value == 1
        await eventually(lambda: home.mode.value == 0)
        assert home.speed.value == 100 and seen[before:] == [{"capabilities": {"mode": "manual"}}]
        marker("PASS_hap_manual_does_not_change_speed")

        if (CFG / "test_yaha").is_file():
            from live_yaha_probe import run_yaha
            await run_yaha(hass, fan=fan, passive=passive, damper=damper, heater=heater,
                           target=temp, eventually=eventually, fields=fields, seen=seen, marker=marker)

        before = len(seen)
        held_refresh = asyncio.Event()
        work = asyncio.create_task(entry.runtime_data.refresh())
        await eventually(lambda: len(seen) > before)
        control = asyncio.create_task(change("fan", "set_percentage", fan, percentage=29))
        await asyncio.sleep(.2)
        assert not control.done() and seen[before:] == [{"capabilities": {}}]
        held_refresh.set()
        await asyncio.gather(work, control)
        held_refresh = None
        await eventually(lambda: hass.states.get(fan).attributes["percentage"] == 29)
        assert seen[before:] == [{"capabilities": {}}, {"capabilities": {"speed": 2}}]
        marker("PASS_user_command_after_slow_poll")

        assert await hass.config_entries.async_unload(entry.entry_id)
        await eventually(lambda: not home.available)
        before = len(seen)
        try:
            home.mode.client_update_value(1)
        except ValueError:
            pass
        else:
            raise AssertionError("Unavailable accessory accepted a command")
        unbind()
        unbind()
        await asyncio.sleep(.2)
        assert len(seen) == before
        marker("PASS_hap_unload_blocks_writes")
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
