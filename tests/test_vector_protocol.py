import unittest

from custom_components.vakio_vector.vector_protocol import PacketError, VectorState, decode_packet


class VectorProtocolTests(unittest.TestCase):
    def test_partial_packets_keep_other_groups_and_follow_field_age(self):
        state = VectorState()
        state.ingest(b'{"capabilities":{"on_off":"on","speed":0,"stepper":1}}', received_at=10)
        state.ingest('{"settings":{"heater_state":"off","disp_rotate":3}}', received_at=14)
        state.ingest('{"capabilities":{"speed":2}}', received_at=16)
        self.assertEqual(state.latest("capabilities", "stepper").value, 1)
        self.assertEqual(state.latest("capabilities", "speed").value, 2)
        self.assertEqual(state.latest("settings", "disp_rotate").value, 3)
        self.assertIsNone(state.fresh("capabilities", "stepper", now=17, max_age=5))
        self.assertEqual(state.fresh("settings", "heater_state", now=17, max_age=5).value, "off")

    def test_retained_snapshot_cannot_mark_online_or_overwrite_live(self):
        state = VectorState()
        state.ingest('{"capabilities":{"on_off":"off","speed":0}}', received_at=10, retained=True)
        self.assertEqual(state.latest("capabilities", "on_off").value, "off")
        self.assertFalse(state.online(now=10, max_age=5))
        self.assertIsNone(state.fresh("capabilities", "speed", now=10, max_age=5))
        state.ingest('{"capabilities":{"on_off":"on","speed":4}}', received_at=11)
        state.ingest('{"capabilities":{"on_off":"off","speed":0}}', received_at=12, retained=True)
        self.assertEqual(state.latest("capabilities", "speed").value, 4)
        self.assertTrue(state.online(now=16, max_age=5))
        self.assertFalse(state.online(now=16.01, max_age=5))

    def test_transport_reconnect_requires_fresh_capabilities_again(self):
        state = VectorState()
        state.ingest('{"capabilities":{"on_off":"on","mode":"smart"}}', received_at=5)
        self.assertTrue(state.online(now=5, max_age=10))
        state.new_epoch()
        self.assertEqual(state.latest("capabilities", "mode").value, "smart")
        self.assertFalse(state.online(now=6, max_age=10))
        state.ingest('{"settings":{"sens_co2":"off"}}', received_at=6)
        self.assertFalse(state.online(now=6, max_age=10))
        state.ingest('{"capabilities":{"on_off":"off"}}', received_at=7)
        self.assertTrue(state.online(now=7, max_age=10))
        self.assertIsNone(state.fresh("capabilities", "mode", now=7, max_age=10))

    def test_retained_arrival_time_does_not_override_delayed_live_packet(self):
        state = VectorState()
        state.ingest('{"capabilities":{"on_off":"off"}}', received_at=10, retained=True)
        state.ingest('{"capabilities":{"on_off":"on"}}', received_at=9)
        self.assertEqual(state.fresh("capabilities", "on_off", now=10, max_age=5).value, "on")

    def test_late_callback_from_previous_subscription_is_ignored(self):
        state = VectorState()
        old_epoch = state.epoch
        current_epoch = state.new_epoch()
        applied = state.ingest('{"capabilities":{"on_off":"on"}}', received_at=4, epoch=old_epoch)
        self.assertEqual(applied, 0)
        self.assertFalse(state.online(now=4, max_age=5))
        state.ingest('{"capabilities":{"on_off":"off"}}', received_at=5, epoch=current_epoch)
        self.assertTrue(state.online(now=5, max_age=5))

    def test_bad_values_and_unknown_fields_do_not_enter_cache(self):
        parsed = decode_packet('{"capabilities":{"speed":true,"heat":31,"stepper":1,"temperature":23,"mode":"auto"},"settings":{"blow_time":0,"disp_rotate":2,"heater_state":"maybe","sens_co2":"off"}}')
        self.assertEqual(parsed, {"capabilities": {"stepper": 1}, "settings": {"disp_rotate": 2, "sens_co2": "off"}})
        self.assertEqual(decode_packet('{"capabilities":[],"settings":null}'), {})
        state = VectorState()
        state.ingest('{"capabilities":{"speed":3}}', received_at=1)
        state.ingest('{"capabilities":{"speed":9}}', received_at=2)
        self.assertEqual(state.latest("capabilities", "speed").value, 3)
        self.assertEqual(state.latest("capabilities", "speed").received_at, 1)

    def test_older_received_time_cannot_override_newer_field(self):
        state = VectorState()
        state.ingest('{"capabilities":{"speed":5}}', received_at=4)
        state.ingest('{"capabilities":{"speed":3,"stepper":1}}', received_at=3)
        self.assertEqual(state.latest("capabilities", "speed").value, 5)
        self.assertEqual(state.latest("capabilities", "stepper").value, 1)

    def test_malformed_or_ambiguous_frames_rejected(self):
        for invalid in ("[]", "{", '{"settings":{},"settings":{}}', '{"settings":{"disp_rotate":NaN}}', b'\xff', " " * 16385):
            with self.subTest(payload=type(invalid).__name__):
                with self.assertRaises(PacketError):
                    decode_packet(invalid)
        state = VectorState()
        state.ingest('{"capabilities":{"speed":3}}', received_at=1)
        with self.assertRaises(PacketError):
            state.ingest("{", received_at=2)
        self.assertEqual(state.latest("capabilities", "speed").value, 3)
