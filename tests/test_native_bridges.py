import unittest

from homekit_contract import FanProjection, passive_action, project, target_mode_action
from render_yaha_native import native_profile


class BridgesTest(unittest.TestCase):
    def profile(self, **overrides):
        args = {
            "fan": "fan.vector", "passive": "switch.passive",
            "damper": "sensor.vector_damper", "heater": "switch.vector_heater",
            "target": "number.vector_target", "key": "bedroom",
        }
        return native_profile(**(args | overrides))

    def test_alice_exposes_one_device_via_native_actions(self):
        cfg = self.profile()
        yaha = cfg["yandex_smart_home"]
        self.assertNotIn("filter", yaha)
        self.assertEqual(list(yaha["entity_config"]), ["fan.vector"])
        fan = yaha["entity_config"]["fan.vector"]
        self.assertEqual(fan["modes"]["fan_speed"]["seven"], "100")
        self.assertEqual(fan["modes"]["ventilation_mode"]["auto"], "smart")
        self.assertEqual(fan["custom_modes"]["ventilation_mode"]["set_mode"]["action"], "fan.turn_on")
        self.assertNotIn("mqtt.publish", str(cfg))
        self.assertNotIn("switch.passive", yaha["entity_config"])

    def test_alice_damper_and_heat_targets_are_isolated(self):
        cfg = self.profile()
        open_actions = cfg["script"]["vector_bedroom_damper"]["sequence"][0]["then"][0]
        self.assertEqual(open_actions["then"][0]["target"]["entity_id"], "switch.passive")
        close_guard = open_actions["else"][0]
        self.assertEqual(close_guard["then"][0]["action"], "switch.turn_off")
        self.assertTrue(close_guard["else"][0]["error"])
        heat_actions = cfg["script"]["vector_bedroom_heater"]["sequence"][0]["then"][0]
        self.assertEqual(heat_actions["then"][0]["target"]["entity_id"], "switch.vector_heater")
        self.assertTrue(self.profile()["script"]["vector_bedroom_damper"]["sequence"][0]["else"][0]["error"])

    def test_rejects_bad_domains_and_script_keys(self):
        for bad in ({"passive": "fan.vector"}, {"key": "../bad"}, {"heater": "switch.passive"}):
            with self.assertRaises(ValueError):
                self.profile(**bad)

    def test_apple_home_passive_is_not_a_running_fan(self):
        self.assertEqual(project("on", 0, "manual", 1), FanProjection(False, 0, 0, True))
        self.assertEqual(project("on", 7, "smart", 1), FanProjection(True, 100, 1, False))
        self.assertEqual(project(None, 7, "smart", 1), FanProjection(None, None, None, None))

    def test_apple_home_mode_change_never_invents_speed(self):
        self.assertEqual(target_mode_action(0), ("fan.set_preset_mode", {"preset_mode": "manual"}))
        self.assertEqual(target_mode_action(1), ("fan.set_preset_mode", {"preset_mode": "smart"}))
        self.assertEqual(passive_action(True), ("switch.turn_on", {}))
        self.assertEqual(passive_action(False), ("switch.turn_off", {}))
        with self.assertRaises(ValueError):
            target_mode_action(True)
