import unittest

from render_yaha import yaha_entry


class YahaTests(unittest.TestCase):
    def test_one_export_with_distinct_controls(self):
        result = yaha_entry("vector_1", "bedroom")
        self.assertEqual(list(result), ["fan.bedroom"])
        v = result["fan.bedroom"]
        self.assertEqual(v["type"], "devices.types.ventilation")
        self.assertEqual(list(v["modes"]["fan_speed"].values()), ["14", "28", "42", "57", "71", "85", "100"])
        self.assertEqual(v["modes"]["fan_speed"]["seven"], "100")
        self.assertEqual(v["modes"]["ventilation_mode"]["auto"], "smart")
        self.assertIn("'speed':0", v["custom_ranges"]["open"]["set_value"]["data"]["payload"])
        self.assertEqual(v["custom_ranges"]["open"]["range"]["precision"], 100)
        self.assertEqual(v["custom_modes"]["thermostat"]["state_entity_id"], "switch.bedroom_heater")
        self.assertNotIn("cool", v["modes"]["thermostat"])
        self.assertEqual(v["custom_ranges"]["open"]["set_value"]["action"], "mqtt.publish")
