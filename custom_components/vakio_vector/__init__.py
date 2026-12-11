"""Native Home Assistant integration for a VAKIO Vector."""
from .const import DOMAIN


async def async_setup_entry(hass, entry):
    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import async_setup

        return await async_setup(hass, entry)
    from homeassistant.const import Platform
    from homeassistant.exceptions import ConfigEntryNotReady

    from .config_flow import legacy_exists
    from .vector_ha_mqtt import async_bind

    if legacy_exists(hass, entry.data["legacy_device_id"]):
        raise ConfigEntryNotReady("Remove the old Vector MQTT package before enabling the native integration")
    try:
        vector, close = await async_bind(hass, entry.data["topic"])
    except RuntimeError as err:
        raise ConfigEntryNotReady("Vector requires the Home Assistant MQTT integration") from err
    entry.runtime_data = vector
    entry.async_on_unload(close)
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.FAN, Platform.SWITCH, Platform.NUMBER, Platform.SELECT, Platform.SENSOR])
    return True


async def async_unload_entry(hass, entry):
    from homeassistant.const import Platform

    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import PLATFORMS

        return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    return await hass.config_entries.async_unload_platforms(entry, [Platform.FAN, Platform.SWITCH, Platform.NUMBER, Platform.SELECT, Platform.SENSOR])
