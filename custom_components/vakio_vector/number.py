"""Native bounded numeric controls; each writes its own Vector field."""
from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityCategory

from .entity import VectorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import platform_entities

        async_add_entities(platform_entities(entry, "number"))
        return
    vector, topic = entry.runtime_data, entry.data["topic"]
    async_add_entities([VectorHeatTarget(vector, topic), VectorBlowTime(vector, topic),
                        VectorDisplayBrightness(vector, topic)])


class VectorInteger(VectorEntity, NumberEntity):
    _attr_native_step = 1
    _group = "settings"

    @property
    def native_value(self):
        return self.fresh(self._field, group=self._group)

    @property
    def available(self):
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value):
        lo, hi = self.native_min_value, self.native_max_value
        if type(value) not in (int, float) or not lo <= value <= hi or int(value) != value:
            raise ServiceValidationError(f"Value must be a whole number from {lo} to {hi}")
        await self.send({self._field: int(value)}, group=self._group)


class VectorHeatTarget(VectorInteger):
    _attr_name = "Heating setpoint"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = 5
    _attr_native_max_value = 30
    _group = "capabilities"
    _field = "heat"

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "heat_target")


class VectorBlowTime(VectorInteger):
    _attr_name = "Boost duration"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_entity_category = EntityCategory.CONFIG
    _field = "blow_time"

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "blow_time")


class VectorDisplayBrightness(VectorInteger):
    _attr_name = "Display brightness"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 5
    _attr_native_max_value = 100
    _attr_entity_category = EntityCategory.CONFIG
    _field = "disp_bright"

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "display_brightness")
