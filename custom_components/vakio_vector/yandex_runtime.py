"""Home Assistant bridge for one explicitly selected Yandex cloud device."""
from datetime import timedelta
import asyncio
import logging
from time import monotonic

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.components.number import NumberEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_entry_oauth2_flow as oauth
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .yandex_api import APIError, CONTROL, YandexAPI, percentage_for_speed, speed_for_percentage

_LOGGER = logging.getLogger(__name__)
TRANSPORT = "yandex"
PLATFORMS = [Platform.FAN, Platform.NUMBER, Platform.SELECT, Platform.SENSOR]
_PRESETS = {"auto": "auto", "manual": "supply_air"}


def control_permitted(requested, token):
    scope = token.get("scope")
    if scope is None:
        return requested  # Provider still enforces the consented scopes.
    scopes = scope.split() if isinstance(scope, str) else scope
    return requested and isinstance(scopes, list) and CONTROL in scopes


class YandexCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, api, oauth_session):
        super().__init__(hass, _LOGGER, config_entry=entry, name="Vector · Yandex", update_interval=timedelta(seconds=45))
        self.api = api
        self.oauth_session = oauth_session
        self.identifier = entry.data["yandex_device_id"]
        self.title = entry.title
        self.wants_control = entry.data.get("yandex_control") is True
        self._write_lock = asyncio.Lock()
        self._retry_at = 0

    @property
    def can_control(self):
        return control_permitted(self.wants_control, self.oauth_session.token)

    async def _async_update_data(self):
        async with self._write_lock:
            return await self._poll_locked()

    async def _poll_locked(self):
        remaining = self._retry_at - monotonic()
        if remaining > 0:
            raise UpdateFailed("Yandex rate limit", retry_after=remaining)
        try:
            return await self.api.read_device(self.identifier)
        except APIError as err:
            if err.status in (401, 403):
                raise ConfigEntryAuthFailed("Yandex access needs authorization") from None
            if err.status == 429:
                delay = err.retry_after or 60
                self._retry_at = monotonic() + delay
                raise UpdateFailed("Yandex rate limit", retry_after=delay) from None
            raise UpdateFailed("Yandex cloud state unavailable") from None

    async def change(self, values):
        async with self._write_lock:
            if not self.can_control:
                raise HomeAssistantError("Yandex cloud entry is read-only")
            if self._retry_at > monotonic():
                raise HomeAssistantError("Yandex cloud is rate-limited")
            try:
                # Bind to a fresh state, not a stale or offline coordinator snapshot.
                current = await self.api.read_device(self.identifier)
                await self.oauth_session.async_ensure_token_valid()
                if not self.can_control:
                    raise HomeAssistantError("Yandex control permission no longer granted")
                updated = await self.api.change(current, values)
            except APIError as err:
                if err.status == 429:
                    self._retry_at = monotonic() + (err.retry_after or 60)
                raise HomeAssistantError("Yandex did not confirm the requested state") from None
            except ValueError:
                raise HomeAssistantError("Value is not advertised by this Vector") from None
            self.async_set_updated_data(updated)


async def async_setup(hass, entry):
    try:
        implementation = await oauth.async_get_config_entry_implementation(hass, entry)
    except oauth.UnknownImplementationError:
        raise ConfigEntryAuthFailed("Add Yandex application credentials") from None
    except oauth.ImplementationUnavailableError:
        raise ConfigEntryNotReady("Yandex OAuth implementation is unavailable") from None
    oauth_session = oauth.OAuth2Session(hass, entry, implementation)

    async def token():
        await oauth_session.async_ensure_token_valid()
        return oauth_session.token.get("access_token")

    api = YandexAPI(async_get_clientsession(hass), token)
    coordinator = YandexCoordinator(hass, entry, api, oauth_session)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


class YandexEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, suffix, name):
        super().__init__(coordinator)
        identifier = coordinator.identifier
        self._attr_unique_id = f"yandex:{identifier}:{suffix}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"yandex:{identifier}")}, manufacturer="VAKIO",
            model="Vector", name=coordinator.title,
        )

    @property
    def available(self):
        return super().available and self.coordinator.data.online


class YandexFan(YandexEntity, FanEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, "fan", None)

    @property
    def is_on(self):
        return self.coordinator.data.values.get("on")

    @property
    def speed_count(self):
        return len(self.coordinator.data.speeds) or 1

    @property
    def percentage(self):
        if self.is_on is False:
            return 0
        data = self.coordinator.data
        return percentage_for_speed(data.values.get("fan_speed"), data.speeds)

    @property
    def preset_modes(self):
        modes = self.coordinator.data.modes.get("program", ())
        return [k for k, v in _PRESETS.items() if v in modes]

    @property
    def preset_mode(self):
        value = self.coordinator.data.values.get("program")
        return next((k for k, v in _PRESETS.items() if v == value), None)

    @property
    def supported_features(self):
        if not self.coordinator.can_control:
            return FanEntityFeature(0)
        data = self.coordinator.data
        flags = FanEntityFeature(0)
        if type(data.values.get("on")) is bool:
            flags |= FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        if data.speeds:
            flags |= FanEntityFeature.SET_SPEED
        if self.preset_modes:
            flags |= FanEntityFeature.PRESET_MODE
        return flags

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        if percentage == 0:
            await self.async_turn_off()
            return
        values = {"on": True}
        if percentage is not None:
            values["fan_speed"] = speed_for_percentage(percentage, self.coordinator.data.speeds)
        if preset_mode is not None:
            values["program"] = _PRESETS[preset_mode]
        await self.coordinator.change(values)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.change({"on": False})

    async def async_set_percentage(self, percentage):
        if percentage == 0:
            await self.async_turn_off()
        else:
            await self.coordinator.change({"fan_speed": speed_for_percentage(percentage, self.coordinator.data.speeds)})

    async def async_set_preset_mode(self, preset_mode):
        await self.coordinator.change({"program": _PRESETS[preset_mode]})


class YandexControlNumber(YandexEntity, NumberEntity):
    def __init__(self, coordinator, instance, label, unit):
        super().__init__(coordinator, instance, label)
        self.instance = instance
        self._attr_native_unit_of_measurement = unit
        self._attr_native_min_value, self._attr_native_max_value, self._attr_native_step = coordinator.data.ranges[instance]

    @property
    def available(self):
        return super().available and self.coordinator.can_control

    @property
    def native_value(self):
        return self.coordinator.data.values.get(self.instance)

    async def async_set_native_value(self, value):
        await self.coordinator.change({self.instance: value})


class YandexThermostat(YandexEntity, SelectEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, "thermostat", "Heating mode")

    @property
    def available(self):
        return super().available and self.coordinator.can_control

    @property
    def options(self):
        return list(self.coordinator.data.modes.get("thermostat", ()))

    @property
    def current_option(self):
        return self.coordinator.data.values.get("thermostat")

    async def async_select_option(self, option):
        await self.coordinator.change({"thermostat": option})


class YandexTemperature(YandexEntity, SensorEntity):
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE

    def __init__(self, coordinator):
        super().__init__(coordinator, "measured_temperature", "Temperature")

    @property
    def native_value(self):
        return self.coordinator.data.current_temperature


def platform_entities(entry, platform):
    c = entry.runtime_data
    if platform == "fan":
        return [YandexFan(c)]
    if platform == "sensor":
        return [YandexTemperature(c)]
    if platform == "number":
        return [YandexControlNumber(c, key, name, unit)
                for key, name, unit in (("temperature", "Target temperature", UnitOfTemperature.CELSIUS),
                                         ("brightness", "Display brightness", "%"))
                if key in c.data.ranges]
    if platform == "select" and c.data.modes.get("thermostat"):
        return [YandexThermostat(c)]
    return []
