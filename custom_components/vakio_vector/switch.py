"""Passive airing is distinct from running the fan."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import ServiceValidationError

from .entity import VectorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([VectorPassive(entry.runtime_data, entry.data["topic"])])


class VectorPassive(VectorEntity, SwitchEntity):
    _attr_name = "Passive ventilation"

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "passive")

    @property
    def is_on(self):
        power, mode, speed, damper = (
            self.fresh(key) for key in ("on_off", "mode", "speed", "stepper")
        )
        if power == "off":
            return False
        if None in (power, mode, speed, damper):
            return None
        return (power, mode, speed, damper) == ("on", "manual", 0, 1)

    async def async_turn_on(self, **kwargs):
        await self.send({"on_off": "on", "mode": "manual", "speed": 0})

    async def async_turn_off(self, **kwargs):
        if self.is_on is None:
            raise ServiceValidationError("Vector passive state is unknown")
        if self.is_on:
            await self.send({"on_off": "off"})
