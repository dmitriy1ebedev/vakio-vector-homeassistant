import json
import unittest

from render import render


def entities(out):
    return {v["default_entity_id"]: v for row in out["mqtt"] for v in row.values()}


class PackageTests(unittest.TestCase):
    def test_exactly_thirteen_entities_and_no_duplicates(self):
        out = self.assert_package(render("bedroom-Vector", "bedroom_vector"))
        self.assertEqual(len(out), 13)
        self.assertEqual(len({s["unique_id"] for s in out.values()}), 13)

    def test_rotation_template_ignores_partial_messages(self):
        rotation = entities(render("vakio_vector"))["select.vakio_vector_display_rotate"]
        template = rotation["value_template"]
        self.assertIn("settings is mapping and settings.disp_rotate is defined", template)
        self.assertIn(".get(settings.disp_rotate | string, '')", template)
        self.assertNotIn("states(", template)
        self.assertEqual(len(rotation["options"]), 4)

    def test_strictly_scoped_topic_and_ids(self):
        out = self.assert_package(render("BedRoom-Unit", "room"))
        for e in out.values():
            self.assertEqual(e["state_topic"], "device/BedRoom-Unit/vector/mode")
            self.assertEqual(e["device"]["identifiers"], ["room"])
            self.assertTrue(e["default_entity_id"].split(".")[1].startswith("room"))
            for k, v in e.items():
                if k.endswith("command_topic"):
                    self.assertEqual(v, "server/BedRoom-Unit/vector/mode")
                    self.assertIs(e["retain"], False)

    def test_passive_is_a_distinct_nonoptimistic_control(self):
        e = entities(render("vakio_vector"))["switch.vakio_vector_passive_air"]
        self.assertEqual(json.loads(e["payload_on"]), {"capabilities": {"on_off": "on", "mode": "manual", "speed": 0}})
        self.assertEqual(json.loads(e["payload_off"]), {"capabilities": {"on_off": "off"}})
        self.assertIs(e["optimistic"], False)
        self.assertIn("c.stepper | int(-1) == 1", e["value_template"])
        self.assertIn("c.speed | int(-1) == 0", e["value_template"])

    def test_damper_template_preserves_state_without_valid_position(self):
        damper = entities(render("bedroom_vector"))["sensor.bedroom_vector_damper"]
        template = damper["value_template"]
        self.assertIn("c is mapping and c.stepper is defined", template)
        self.assertIn("m.get(c.stepper | string, states('sensor.bedroom_vector_damper'))", template)
        self.assertNotIn("c.stepper | int", template)

    def test_speed_heat_and_sensor_boundaries(self):
        e = entities(render("vakio_vector"))
        self.assertEqual((e["fan.vakio_vector"]["speed_range_min"], e["fan.vakio_vector"]["speed_range_max"]), (1, 7))
        self.assertEqual((e["number.vakio_vector_heat"]["min"], e["number.vakio_vector_heat"]["max"]), (5, 30))
        self.assertEqual(json.loads(e["switch.vakio_vector_heater"]["payload_on"]), {"settings": {"heater_state": "on"}})
        for key in ("binary_sensor.vakio_vector_co2_sensor", "sensor.vakio_vector_damper"):
            self.assertNotIn("command_topic", e[key])
        self.assertNotIn("sensor.vakio_vector_co2", e)

    def test_no_subscription_wildcards_or_invalid_ids(self):
        for topic in ("", "server/foo", "#", "foo+", "foo\nbar"):
            with self.subTest(topic=topic), self.assertRaises(ValueError):
                render(topic)
        with self.assertRaises(ValueError):
            render("good", "bad-id")

    def test_poll_only_requests_state(self):
        self.assertNotIn("automation", render("vector"))
        a = render("vector", poll=True)["automation"][0]
        msg = a["actions"][0]["data"]
        self.assertEqual(json.loads(msg["payload"]), {"capabilities": {}})
        self.assertFalse(msg["retain"])
        self.assertEqual(a["triggers"][0], {"trigger": "homeassistant", "event": "start"})
        self.assertEqual(msg["topic"], "server/vector/vector/mode")

    def assert_package(self, package):
        self.assertEqual(len(package["mqtt"]), 13)
        return entities(package)


if __name__ == "__main__":
    unittest.main()
