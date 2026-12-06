import importlib.util
import unittest
from types import SimpleNamespace

from homekit_accessory import VectorEntities, make_accessory
from homekit_contract import project


@unittest.skipUnless(importlib.util.find_spec("pyhap"), "optional real HAP-python runtime")
class HapAccessoryTest(unittest.TestCase):
    def setUp(self):
        from pyhap.loader import Loader

        self.actions = []
        self.events = []
        driver = SimpleNamespace(loader=Loader(), publish=lambda *args: self.events.append(args))
        self.vector = make_accessory(
            driver, "Vector", VectorEntities("fan.vector", "switch.vector_air"),
            lambda action, data: self.actions.append((action, data)), aid=2,
        )

    def test_one_linked_accessory_with_zero_blower(self):
        v = self.vector
        v.apply_projection(project("on", 0, "manual", 1))
        self.assertTrue(v.available)
        hap = v.to_HAP()
        fan_id = v.iid_manager.get_iid(v.fan_service)
        passive_id = v.iid_manager.get_iid(v.passive_service)
        fan = next(s for s in hap["services"] if s["iid"] == fan_id)
        self.assertEqual(hap["aid"], 2)
        self.assertTrue(fan["primary"])
        self.assertEqual(fan["linked"], [passive_id])
        self.assertEqual((v.active.value, v.current.value, v.speed.value, v.passive.value),
                         (0, 0, 0, True))
        self.assertEqual(len(hap["services"]), 3)  # info, fan, passive

    def test_manual_write_requires_readback_and_does_not_change_speed(self):
        v = self.vector
        v.apply_projection(project("on", 7, "smart", 1), notify=False)
        v.mode.client_update_value(0)
        self.assertEqual(v.mode.value, 1)
        self.assertEqual(v.speed.value, 100)
        self.assertEqual(self.actions, [("fan.set_preset_mode",
                                         {"entity_id": "fan.vector", "preset_mode": "manual"})])
        v.apply_projection(project("on", 7, "manual", 1), notify=False)
        self.assertEqual(v.mode.value, 0)

    def test_passive_switch_and_rotation_are_independent(self):
        v = self.vector
        v.apply_projection(project("on", 0, "manual", 1), notify=False)
        v.speed.client_update_value(0)
        v.active.client_update_value(0)
        self.assertEqual(self.actions, [])
        v.passive.client_update_value(False)
        self.assertTrue(v.passive.value)
        self.assertEqual(self.actions, [("switch.turn_off", {"entity_id": "switch.vector_air"})])

    def test_unavailable_vector_does_not_accept_control(self):
        v = self.vector
        self.assertFalse(v.available)
        with self.assertRaises(ValueError):
            v.mode.client_update_value(1)
        self.assertEqual(self.actions, [])
