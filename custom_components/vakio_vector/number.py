"""Outlet heating target; not a measured temperature or a power switch."""
from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import ServiceValidationError

from .entity import VectorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([VectorHeatTarget(entry.runtime_data, entry.data["topic"])])


class VectorHeatTarget(VectorEntity, NumberEntity):
    _attr_name = "Heating setpoint"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = 5
    _attr_native_max_value = 30
    _attr_native_step = 1

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "heat_target")

    @property
    def native_value(self):
        return self.fresh("heat")

    @property
    def available(self):
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value):
        if type(value) not in (int, float) or not 5 <= value <= 30 or int(value) != value:
            raise ServiceValidationError("Vector heating setpoint must be a whole °C from 5 to 30")
        await self.send({"heat": int(value)})
