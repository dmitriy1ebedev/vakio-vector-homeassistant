"""Configure one native Vector per broker topic."""
import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .vector_mqtt import valid_topic


def legacy_exists(hass, legacy_id):
    registry = dr.async_get(hass)
    identifiers = {("mqtt", legacy_id)}
    # Any matching legacy device blocks installation, even when newer HA
    # allows the same MQTT identifier in several config entries.
    if (get_devices := getattr(registry, "async_get_devices", None)) is not None:
        return bool(get_devices(identifiers=identifiers))
    return registry.async_get_device(identifiers=identifiers) is not None


class VectorConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            topic = user_input["topic"].strip()
            legacy_id = (user_input.get("legacy_device_id") or topic.lower().replace("-", "_")).strip()
            if not valid_topic(topic):
                errors["topic"] = "invalid_topic"
            elif not re.fullmatch(r"[a-z0-9_]{1,64}", legacy_id):
                errors["legacy_device_id"] = "invalid_legacy_device_id"
            else:
                await self.async_set_unique_id(topic)
                self._abort_if_unique_id_configured()
                if legacy_exists(self.hass, legacy_id):
                    errors["base"] = "legacy_exists"
                elif not self.hass.config_entries.async_entries("mqtt"):
                    errors["base"] = "mqtt_required"
                else:
                    return self.async_create_entry(
                        title=f"VAKIO Vector ({topic})",
                        data={"topic": topic, "legacy_device_id": legacy_id},
                    )
        data = user_input or {}
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=vol.Schema({
                vol.Required("topic", default=data.get("topic", "vakio_vector")): str,
                vol.Optional("legacy_device_id", description={
                    "suggested_value": data.get("legacy_device_id", "")
                }): str,
            }),
        )
