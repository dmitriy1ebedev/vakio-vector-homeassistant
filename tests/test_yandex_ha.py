"""Optional integration-contract tests using installed Home Assistant Core, no network."""
from importlib.util import find_spec
from tempfile import TemporaryDirectory
from types import MappingProxyType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

if find_spec("homeassistant") is not None:
    from homeassistant import config_entries
    from homeassistant.components.fan import FanEntityFeature
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.vakio_vector.config_flow import VectorConfigFlow
    from custom_components.vakio_vector.yandex_api import parse_snapshot
    from custom_components.vakio_vector.yandex_runtime import YandexCoordinator, platform_entities
    from test_yandex_api import ID, vector


@unittest.skipUnless(find_spec("homeassistant"), "Home Assistant test environment not installed")
class YandexHATests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hass = HomeAssistant(tmp.name)
        self.hass.config_entries = config_entries.ConfigEntries(self.hass, {})

    def flow(self):
        f = VectorConfigFlow()
        f.hass = self.hass
        f.handler = "vakio_vector"
        f.flow_id = "synthetic-flow"
        f.context = {"source": config_entries.SOURCE_USER}
        return f

    def entry(self, control=False):
        return config_entries.ConfigEntry(
            domain="vakio_vector", title="Synthetic Vector", version=1, minor_version=1,
            source=config_entries.SOURCE_USER, options={}, unique_id="yandex:" + ID,
            discovery_keys=MappingProxyType({}), subentries_data=None,
            data={"transport": "yandex", "yandex_device_id": ID, "yandex_control": control},
        )

    async def test_flow_requests_read_only_by_default_then_explicit_control(self):
        flow = self.flow()
        self.assertEqual((await flow.async_step_user({"yandex_cloud": True}))["step_id"], "yandex")
        with patch.object(flow, "async_step_pick_implementation", new_callable=AsyncMock) as pick:
            await flow.async_step_yandex({"yandex_control": False})
            self.assertEqual(flow.extra_authorize_data, {"scope": "iot:view"})
            await flow.async_step_yandex({"yandex_control": True})
            self.assertEqual(flow.extra_authorize_data, {"scope": "iot:view iot:control"})
            self.assertEqual(pick.await_count, 2)

    async def test_oauth_flow_explicitly_selects_exact_ventilation_id(self):
        flow = self.flow()
        api = SimpleNamespace(inventory=AsyncMock(return_value={ID: "Synthetic"}), read_device=AsyncMock())
        with (patch("custom_components.vakio_vector.config_flow.YandexAPI", return_value=api),
              patch("custom_components.vakio_vector.config_flow.async_get_clientsession", return_value=object())):
            form = await flow.async_oauth_create_entry({"token": {"access_token": "fixture"}, "auth_implementation": "fixture"})
            self.assertEqual(form["step_id"], "yandex_device")
            self.assertEqual(api.read_device.await_count, 0)
            invalid = await flow.async_step_yandex_device({"yandex_device_id": "unlisted"})
            self.assertEqual(invalid["errors"]["base"], "yandex_device_unavailable")
            result = await flow.async_step_yandex_device({"yandex_device_id": ID})
            self.assertEqual(result["data"]["transport"], "yandex")
            self.assertEqual(result["data"]["yandex_device_id"], ID)
            self.assertFalse(result["data"]["yandex_control"])

    async def test_actual_ha_fan_read_only_mode_never_dispatches(self):
        entry = self.entry()
        api = SimpleNamespace(read_device=AsyncMock(), change=AsyncMock())
        session = SimpleNamespace(token={"scope": "iot:view"}, async_ensure_token_valid=AsyncMock())
        c = YandexCoordinator(self.hass, entry, api, session)
        c.data = parse_snapshot(vector(), ID)
        entry.runtime_data = c
        fan, = platform_entities(entry, "fan")
        self.assertEqual(fan.speed_count, 8)
        self.assertEqual(fan.percentage, 13)
        self.assertEqual(fan.supported_features, FanEntityFeature(0))
        with self.assertRaises(HomeAssistantError):
            await fan.async_set_percentage(25)
        api.read_device.assert_not_awaited()
        api.change.assert_not_awaited()

    async def test_diagnostics_do_not_export_oauth_or_device_identity(self):
        from custom_components.vakio_vector.diagnostics import async_get_config_entry_diagnostics

        entry = self.entry()
        session = SimpleNamespace(token={"access_token": "fixture-oauth-secret", "scope": "iot:view"})
        c = YandexCoordinator(self.hass, entry, object(), session)
        c.data = parse_snapshot(vector(), ID)
        entry.runtime_data = c
        diagnostics = await async_get_config_entry_diagnostics(self.hass, entry)
        self.assertEqual(diagnostics["link"]["advertised_speed_count"], 8)
        self.assertNotIn(ID, str(diagnostics))
        self.assertNotIn("fixture-oauth-secret", str(diagnostics))

    async def test_control_requires_opt_in_and_verified_state(self):
        entry = self.entry(control=True)
        old, fresh = parse_snapshot(vector(), ID), parse_snapshot(vector(speed="two"), ID)
        api = SimpleNamespace(read_device=AsyncMock(return_value=old), change=AsyncMock(return_value=fresh))
        session = SimpleNamespace(token={"scope": "iot:view iot:control"}, async_ensure_token_valid=AsyncMock())
        c = YandexCoordinator(self.hass, entry, api, session)
        c.data = old
        entry.runtime_data = c
        fan, = platform_entities(entry, "fan")
        self.assertTrue(fan.supported_features & FanEntityFeature.SET_SPEED)
        with patch.object(c, "async_set_updated_data") as update:
            await fan.async_set_percentage(25)
            update.assert_called_once_with(fresh)
        api.change.assert_awaited_once_with(old, {"fan_speed": "two"})
        session.token = {"scope": "iot:view"}
        with self.assertRaises(HomeAssistantError):
            await fan.async_set_percentage(50)
        self.assertEqual(api.change.await_count, 1)
