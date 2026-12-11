"""Configure a local Vector or the public Yandex Smart Home transport."""
import logging
import re

import voluptuous as vol
from aiohttp import ClientError
from homeassistant.helpers import config_entry_oauth2_flow, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .vector_mqtt import valid_topic
from .yandex_api import APIError, CONTROL, VIEW, YandexAPI

_LOGGER = logging.getLogger(__name__)


def legacy_exists(hass, legacy_id):
    registry = dr.async_get(hass)
    identifiers = {("mqtt", legacy_id)}
    # Any matching legacy device blocks installation, even when newer HA
    # allows the same MQTT identifier in several config entries.
    if (get_devices := getattr(registry, "async_get_devices", None)) is not None:
        return bool(get_devices(identifiers=identifiers))
    return registry.async_get_device(identifiers=identifiers) is not None


class VectorConfigFlow(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN
    VERSION = 1
    _yandex_control = False
    _yandex_existing = None

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            if user_input.get("yandex_cloud"):
                return await self.async_step_yandex()
            if any(entry.data.get("transport") == "yandex" for entry in self._async_current_entries()):
                return self.async_abort(reason="transport_conflict")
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
                vol.Optional("yandex_cloud", default=False): bool,
                vol.Optional("legacy_device_id", description={
                    "suggested_value": data.get("legacy_device_id", "")
                }): str,
            }),
        )


    @property
    def logger(self):
        return _LOGGER

    @property
    def extra_authorize_data(self):
        return {"scope": f"{VIEW} {CONTROL}" if self._yandex_control else VIEW}

    async def async_step_yandex(self, user_input=None):
        if self._yandex_existing is None and self._async_current_entries():
            return self.async_abort(reason="transport_conflict")
        if user_input is not None:
            self._yandex_control = user_input.get("yandex_control") is True
            return await self.async_step_pick_implementation(
                {"implementation": self._yandex_existing.data["auth_implementation"]}
                if self._yandex_existing else None
            )
        return self.async_show_form(
            step_id="yandex",
            data_schema=vol.Schema({
                vol.Optional("yandex_control",
                             default=bool(self._yandex_existing and self._yandex_existing.data.get("yandex_control"))): bool,
            }),
        )

    async def async_oauth_create_entry(self, data):
        async def token():
            return data["token"].get("access_token")

        api = YandexAPI(async_get_clientsession(self.hass), token)
        if self._yandex_existing is not None:
            try:
                await api.read_device(self._yandex_existing.data["yandex_device_id"])
            except (APIError, ClientError, TimeoutError, ValueError):
                return self.async_abort(reason="yandex_device_unavailable")
            return self.async_update_reload_and_abort(
                self._yandex_existing, data_updates={**data, "yandex_control": self._yandex_control}
            )
        try:
            self._yandex_choices = await api.inventory()
        except (APIError, ClientError, TimeoutError, ValueError):
            return self.async_abort(reason="yandex_cannot_connect")
        if not self._yandex_choices:
            return self.async_abort(reason="yandex_no_ventilation")
        self._yandex_oauth_data = data
        return await self.async_step_yandex_device()

    async def async_step_yandex_device(self, user_input=None):
        errors = {}
        if user_input is not None:
            selected = user_input["yandex_device_id"]
            if selected not in self._yandex_choices:
                errors["base"] = "yandex_device_unavailable"
            else:
                async def token():
                    return self._yandex_oauth_data["token"].get("access_token")

                try:
                    api = YandexAPI(async_get_clientsession(self.hass), token)
                    await api.read_device(selected)
                except (APIError, ClientError, TimeoutError, ValueError):
                    errors["base"] = "yandex_device_unavailable"
                else:
                    await self.async_set_unique_id(f"yandex:{selected}")
                    self._abort_if_unique_id_configured()
                    if self._async_current_entries():
                        return self.async_abort(reason="transport_conflict")
                    return self.async_create_entry(
                        title=f"VAKIO Vector · {self._yandex_choices[selected]}",
                        data={
                            **self._yandex_oauth_data,
                            "transport": "yandex",
                            "yandex_device_id": selected,
                            "yandex_control": self._yandex_control,
                        },
                    )
        return self.async_show_form(
            step_id="yandex_device", errors=errors,
            data_schema=vol.Schema({vol.Required("yandex_device_id"): vol.In(self._yandex_choices)}),
        )

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        if entry.data.get("transport") != "yandex":
            return self.async_abort(reason="unsupported_reconfigure")
        self._yandex_existing = entry
        return await self.async_step_yandex(user_input)

    async def async_step_reauth(self, entry_data):
        if entry_data.get("transport") == "yandex":
            self._yandex_existing = self._get_reauth_entry()
            self._yandex_control = self._yandex_existing.data.get("yandex_control") is True
            return await self.async_step_pick_implementation(
                {"implementation": self._yandex_existing.data["auth_implementation"]}
            )
        return self.async_abort(reason="transport_conflict")
