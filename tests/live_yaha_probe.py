"""Exercise the actual Yaha capability executor without its cloud connection."""
import asyncio
from types import SimpleNamespace

from homeassistant.core import Context
from homeassistant.helpers.config_validation import SCRIPT_SCHEMA
from homeassistant.helpers.script import Script

from render_yaha_native import native_profile


def load_yaha():
    # The exact Yaha package is staged only in the no-network HA fixture.
    from custom_components.yandex_smart_home import CONFIG_SCHEMA
    from custom_components.yandex_smart_home.device import Device
    from custom_components.yandex_smart_home.entry_data import ConfigEntryData
    from custom_components.yandex_smart_home.helpers import APIError, ActionNotAllowedError
    from custom_components.yandex_smart_home.schema import CapabilityInstanceAction
    from pydantic import TypeAdapter

    return CONFIG_SCHEMA, Device, ConfigEntryData, APIError, ActionNotAllowedError, TypeAdapter(CapabilityInstanceAction)


async def run_yaha(hass, *, fan, passive, damper, heater, target, eventually, fields, seen, marker):
    schema, Device, ConfigEntryData, APIError, ActionNotAllowedError, parser = await hass.async_add_executor_job(load_yaha)
    package = native_profile(fan=fan, passive=passive, damper=damper,
                             heater=heater, target=target, key="lab", name="Vector", room="Lab")
    config = schema(package)
    entries = config["yandex_smart_home"]["entity_config"]
    assert set(entries) == {fan}
    for name, spec in package["script"].items():
        script = Script(hass, SCRIPT_SCHEMA(spec["sequence"]), name, "script")

        async def service(call, script=script):
            await script.async_run(run_variables=call.data, context=call.context)

        assert not hass.services.has_service("script", name)
        hass.services.async_register("script", name, service)
    # Instantiate the real projection/executor, but never call cloud setup or advertise devices.
    entry = SimpleNamespace(options={}, data={"connection_type": "cloud"})
    entry_data = ConfigEntryData(hass, entry, entity_config=entries)

    def device():
        return Device(hass, entry_data, fan, hass.states.get(fan))

    async def action(kind, instance, value):
        request = parser.validate_python({
            "type": "devices.capabilities." + kind, "state": {"instance": instance, "value": value},
        })
        return await device().execute(Context(), request)

    description = await device().describe()
    assert description.id == fan and description.type == "devices.types.ventilation"
    capabilities = {(item.type, item.instance) for item in device().get_capabilities()}
    assert {("devices.capabilities.on_off", "on"), ("devices.capabilities.range", "open"),
            ("devices.capabilities.range", "temperature"), ("devices.capabilities.mode", "thermostat"),
            ("devices.capabilities.mode", "ventilation_mode"), ("devices.capabilities.mode", "fan_speed")} <= capabilities
    marker("PASS_yaha_one_card")

    await action("on_off", "on", False)
    await eventually(lambda: hass.states.is_state(fan, "off"))
    before = len(seen)
    await action("range", "open", 100)
    await eventually(lambda: hass.states.is_state(passive, "on"))
    assert hass.states.get(fan).attributes["percentage"] == 0
    assert seen[before:] == [{"capabilities": {"on_off": "on", "mode": "manual", "speed": 0}}]
    marker("PASS_yaha_damper_without_blower")

    before = len(seen)
    await action("range", "open", 0)
    await eventually(lambda: hass.states.is_state(fan, "off"))
    assert seen[before:] == [{"capabilities": {"on_off": "off"}}]
    marker("PASS_yaha_close_passive")
    before = len(seen)
    await action("mode", "ventilation_mode", "auto")
    await eventually(lambda: hass.states.get(fan).attributes["preset_mode"] == "smart")
    assert seen[before:] == [{"capabilities": {"on_off": "on", "mode": "smart"}}]
    before = len(seen)
    await action("mode", "fan_speed", "seven")
    await eventually(lambda: hass.states.get(fan).attributes["percentage"] == 100)
    assert seen[before:] == [{"capabilities": {"speed": 7}}] and fields["mode"] == "smart"
    marker("PASS_yaha_auto_and_speed_seven")

    before = len(seen)
    try:
        await action("range", "open", 0)
    except (APIError, ActionNotAllowedError):
        pass
    else:
        raise AssertionError("Alice accepted closing the damper while the blower was active")
    await asyncio.sleep(.2)
    assert len(seen) == before and hass.states.is_state(fan, "on")
    marker("PASS_yaha_close_does_not_stop_active_blower")

    before = len(seen)
    await action("mode", "thermostat", "heat")
    await eventually(lambda: hass.states.is_state(heater, "on"))
    await action("range", "temperature", 25)
    await eventually(lambda: float(hass.states.get(target).state) == 25)
    await action("mode", "thermostat", "fan_only")
    await eventually(lambda: hass.states.is_state(heater, "off"))
    assert seen[before:] == [{"settings": {"heater_state": "on"}}, {"capabilities": {"heat": 25}},
                             {"settings": {"heater_state": "off"}}]
    assert fields["speed"] == 7 and fields["mode"] == "smart"
    marker("PASS_yaha_heater_and_target_independent")
