"""Read the actual damper position; there is no position setter."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity

from .entity import VectorEntity

_DAMPER = ("opening", "open", "closing", "closed")


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import platform_entities

        async_add_entities(platform_entities(entry, "sensor"))
        return
    async_add_entities([VectorDamper(entry.runtime_data, entry.data["topic"])])


class VectorDamper(VectorEntity, SensorEntity):
    _attr_name = "Damper position"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(_DAMPER)

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "damper")

    @property
    def native_value(self):
        value = self.fresh("stepper")
        return _DAMPER[value] if value is not None else None

    @property
    def available(self):
        return super().available and self.native_value is not None
