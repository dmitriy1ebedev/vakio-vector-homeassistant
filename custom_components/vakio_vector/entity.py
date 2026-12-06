"""Common state, actual MQTT confirmation, and shared device identity."""
from datetime import timedelta
from time import monotonic

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN, MAX_AGE
from .vector_mqtt import VectorBusy, VectorUnavailable


class VectorEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, vector, topic, key):
        self.vector = vector
        self._attr_unique_id = f"{topic}:{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, topic)}, manufacturer="VAKIO", model="Vector", name="VAKIO Vector",
        )

    def fresh(self, key, *, group="capabilities"):
        field = self.vector.state.fresh(group, key, now=monotonic(), max_age=MAX_AGE)
        return field.value if field is not None else None

    @property
    def available(self):
        return self.fresh("on_off") is not None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.vector.listen(self.async_schedule_update_ha_state))
        self.async_on_remove(async_track_time_interval(
            self.hass, self._async_check_freshness, timedelta(seconds=15)
        ))

    async def _async_check_freshness(self, _now):
        self.async_write_ha_state()

    async def send(self, values, *, group="capabilities"):
        try:
            await self.vector.command({group: values})
        except (VectorUnavailable, VectorBusy, TimeoutError) as err:
            raise HomeAssistantError("Vector did not confirm the requested state") from err
