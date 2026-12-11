"""Power, seven speeds, and the actual Vector manual/Smart modes."""
from math import ceil

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.exceptions import ServiceValidationError

from .entity import VectorEntity

_MODES = ["manual", "smart"]


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import platform_entities

        async_add_entities(platform_entities(entry, "fan"))
        return
    async_add_entities([VectorFan(entry.runtime_data, entry.data["topic"])])


class VectorFan(VectorEntity, FanEntity):
    _attr_name = None
    _attr_speed_count = 7
    _attr_preset_modes = _MODES
    _attr_supported_features = (
        FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        | FanEntityFeature.SET_SPEED | FanEntityFeature.PRESET_MODE
    )

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "fan")

    @property
    def is_on(self):
        power = self.fresh("on_off")
        return None if power is None else power == "on"

    @property
    def percentage(self):
        if self.is_on is False:
            return 0
        speed = self.fresh("speed")
        return None if self.is_on is None or speed is None else ceil(speed * 100 / 7)

    @property
    def preset_mode(self):
        return self.fresh("mode")

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        if percentage == 0:
            await self.async_turn_off()
            return
        values = {"on_off": "on"}
        if percentage is not None:
            values["speed"] = _speed(percentage)
        if preset_mode is not None:
            if preset_mode not in _MODES:
                raise ServiceValidationError("Unsupported Vector mode")
            values["mode"] = preset_mode
        await self.send(values)

    async def async_turn_off(self, **kwargs):
        await self.send({"on_off": "off"})

    async def async_set_percentage(self, percentage):
        if percentage == 0:
            await self.async_turn_off()
        else:
            await self.send({"speed": _speed(percentage)})

    async def async_set_preset_mode(self, preset_mode):
        if preset_mode not in _MODES:
            raise ServiceValidationError("Unsupported Vector mode")
        await self.send({"mode": preset_mode})


def _speed(percentage):
    if type(percentage) is not int or not 1 <= percentage <= 100:
        raise ServiceValidationError("Vector speed must be from 1 to 100 percent")
    return max(1, round(percentage * 7 / 100))
