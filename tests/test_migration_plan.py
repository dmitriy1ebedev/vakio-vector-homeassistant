from pathlib import Path
import unittest

from migration_plan import plan_entity_ids


def row(device_id, platform, entity_id, unique_id):
    return dict(device_id=device_id, platform=platform, entity_id=entity_id, unique_id=unique_id)


class MigrationPlanTest(unittest.TestCase):
    def setUp(self):
        # Actual legacy discovery IDs, with a different configured prefix.
        from json import loads
        raw = loads((Path(__file__).parents[1] / "entities.json").read_text())
        self.legacy = [row("old", "mqtt", entry["eid"].replace("vakio_vector", "bedroom"),
                           entry["obj"]["unique_id"].replace("vakio_vector", "bedroom")) for entry in raw]
        self.native = [row("new", "vakio_vector", f"{domain}.native_{key}", f"ROOM-01:{key}")
                       for domain, key in (
                       ("fan", "fan"), ("switch", "passive"), ("switch", "heater"),
                       ("number", "heat_target"), ("switch", "boost"), ("number", "blow_time"),
                       ("number", "display_brightness"), ("select", "display_orientation"),
                       ("switch", "display_auto"), ("switch", "display_always"),
                       ("switch", "display_wakeup"), ("sensor", "damper"))]

    def plan(self, legacy=None, current=None):
        return plan_entity_ids(topic="ROOM-01", slug="bedroom",
                               legacy_rows=self.legacy if legacy is None else legacy,
                               current_rows=iter(self.native if current is None else current),
                               legacy_device="old", native_device="new")

    def test_exact_12_compatible_entities_and_unmapped_co2(self):
        p = self.plan()
        self.assertEqual(len(p.renames), 12)
        self.assertEqual(p.unmapped_legacy, ("binary_sensor.bedroom_co2_sensor",))
        self.assertEqual(p.blockers, ())
        self.assertIn("switch.bedroom_passive_air", [r.keep_id for r in p.renames])

    def test_keeps_user_alias_and_refuses_collision(self):
        self.legacy[-1]["entity_id"] = "switch.window_ventilation"
        self.assertIn("switch.window_ventilation", [r.keep_id for r in self.plan().renames])
        collision = row("other", "mqtt", "switch.window_ventilation", "someone_else")
        p = self.plan(current=[*self.native, collision])
        self.assertEqual(p.blockers, ("Entity ID already in use: switch.window_ventilation",))

    def test_already_preserved_and_wrong_device_are_distinct(self):
        self.native[0]["entity_id"] = "fan.bedroom"
        self.assertEqual(self.plan().unchanged, ("fan.bedroom",))
        self.native[0]["device_id"] = "other"
        self.assertIn("No native match for fan.bedroom", " ".join(self.plan().blockers))

    def test_never_matches_wrong_domain_or_duplicate_registry(self):
        self.native[0]["entity_id"] = "switch.bad_fan"
        self.assertIn("Domain mismatch", " ".join(self.plan().blockers))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.plan(current=[*self.native, self.native[0]])
