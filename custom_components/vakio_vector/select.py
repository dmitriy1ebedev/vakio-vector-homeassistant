"""Vector display orientation without optimistic state."""
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityCategory

from .entity import VectorEntity

_ORIENTATIONS = ("Portrait", "Portrait inverted", "Landscape", "Landscape inverted")


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("transport") == "yandex":
        from .yandex_runtime import platform_entities

        async_add_entities(platform_entities(entry, "select"))
        return
    async_add_entities([VectorOrientation(entry.runtime_data, entry.data["topic"])])


class VectorOrientation(VectorEntity, SelectEntity):
    _attr_name = "Display orientation"
    _attr_options = list(_ORIENTATIONS)
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, vector, topic):
        super().__init__(vector, topic, "display_orientation")

    @property
    def current_option(self):
        orientation = self.fresh("disp_rotate", group="settings")
        return _ORIENTATIONS[orientation] if orientation is not None else None

    @property
    def available(self):
        return super().available and self.current_option is not None

    async def async_select_option(self, option):
        if option not in _ORIENTATIONS:
            raise ServiceValidationError("Unsupported Vector display orientation")
        await self.send({"disp_rotate": _ORIENTATIONS.index(option)}, group="settings")
