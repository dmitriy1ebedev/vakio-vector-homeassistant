from dataclasses import replace
import unittest

from passive_rollback import Snapshot, UnsafeRollback, restore_passive, validate_baseline


OFF = Snapshot(5, "off", "smart", 2, 3, "off", "off")
ON = Snapshot(5, "on", "smart", 2, 1, "off", "off")
PASSIVE = Snapshot(5, "on", "manual", 0, 1, "off", "off")


class Device:
    def __init__(self, state, *, lose_reply=False, wrong_stepper=False, new_epoch=False):
        self.state = state
        self.lose_reply = lose_reply
        self.wrong_stepper = wrong_stepper
        self.new_epoch = new_epoch
        self.writes = []
        self.reads = 0

    async def read(self):
        self.reads += 1
        return self.state

    async def write(self, fields):
        self.writes.append(fields)
        state = replace(self.state, **fields)
        if "on_off" in fields and not self.wrong_stepper:
            state = replace(state, stepper=3 if fields["on_off"] == "off" else 1)
        if self.new_epoch:
            state = replace(state, epoch=state.epoch + 1)
        self.state = state
        if self.lose_reply:
            raise TimeoutError("reply lost")


class PassiveRollbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_off_restored_without_turning_on_blower_on_lost_replies(self):
        dev = Device(PASSIVE, lose_reply=True)
        result = await restore_passive(OFF, read=dev.read, write=dev.write)
        self.assertTrue(result.confirmed)
        self.assertEqual(dev.state, OFF)
        self.assertEqual(dev.writes, [{"on_off":"off"}, {"mode":"smart"}, {"speed":2}])
        self.assertEqual(dev.reads, 5)

    async def test_smart_restored_after_nonzero_blower(self):
        dev = Device(PASSIVE)
        result = await restore_passive(ON, read=dev.read, write=dev.write)
        self.assertTrue(result.confirmed)
        self.assertEqual(dev.writes, [{"on_off":"on","mode":"manual","speed":2}, {"mode":"smart"}])
        self.assertEqual(dev.state, ON)

    async def test_damper_failure_cannot_confirm_rollback_or_trigger_more_writes(self):
        dev = Device(PASSIVE, wrong_stepper=True)
        result = await restore_passive(OFF, read=dev.read, write=dev.write)
        self.assertFalse(result.confirmed)
        self.assertIn("stepper", result.unverified)
        self.assertEqual(dev.writes, [{"on_off":"off"}])

    async def test_external_changes_and_new_epoch_are_not_overwritten(self):
        for state in (replace(PASSIVE, heater_state="on"), replace(PASSIVE, speed=4)):
            dev = Device(state)
            with self.assertRaises(UnsafeRollback):
                await restore_passive(OFF, read=dev.read, write=dev.write)
            self.assertEqual(dev.writes, [])
        dev = Device(PASSIVE, new_epoch=True)
        with self.assertRaisesRegex(UnsafeRollback, "epoch"):
            await restore_passive(OFF, read=dev.read, write=dev.write)
        self.assertEqual(dev.writes, [{"on_off":"off"}])

    async def test_already_restored_does_not_send_an_action(self):
        dev = Device(ON)
        result = await restore_passive(ON, read=dev.read, write=dev.write)
        self.assertTrue(result.confirmed)
        self.assertEqual(result.steps, 0)
        self.assertEqual(dev.writes, [])

    def test_bad_baseline_is_rejected(self):
        for bad in (replace(ON, stepper=0), replace(ON, heater_state="on"),
                    replace(ON, speed=True), replace(ON, blow="on"), PASSIVE):
            with self.assertRaises(UnsafeRollback):
                validate_baseline(bad)
