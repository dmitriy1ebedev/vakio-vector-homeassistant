import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.vakio_vector.vector_mqtt import VectorBusy, VectorMqtt, VectorUnavailable


class MqttTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 10
        self.sent = []
        self.ready = asyncio.Event()
        self.vector = VectorMqtt("test", self.publish, clock=lambda: self.now)
        self.epoch = self.vector.connection(True)
        self.feed({"on_off": "off"})

    async def publish(self, topic, payload, **options):
        self.sent.append((topic, json.loads(payload), options))
        self.ready.set()

    def feed(self, values, *, retain=False, epoch=None, timestamp=None, topic=None):
        self.now += 1
        self.vector.receive(
            SimpleNamespace(topic=topic or self.vector.up, retain=retain,
                            timestamp=self.now if timestamp is None else timestamp,
                            payload=json.dumps({"capabilities": values})),
            self.epoch if epoch is None else epoch,
        )

    async def start(self, action):
        task = asyncio.create_task(action)
        await asyncio.wait_for(self.ready.wait(), 1)
        return task

    async def test_passive_requires_fresh_speed_zero_and_open_damper(self):
        values = {"on_off": "on", "mode": "manual", "speed": 0}
        task = await self.start(self.vector.command({"capabilities": values}))
        self.feed({**values, "stepper": 1}, retain=True)
        self.feed({**values, "stepper": 0})
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.feed({"stepper": 1})
        await asyncio.wait_for(task, 1)
        self.assertEqual(self.sent, [(self.vector.down, {"capabilities": values},
                                      {"qos": 0, "retain": False})])

    async def test_reconnect_rejects_pending_and_does_not_replay(self):
        task = await self.start(self.vector.command({"capabilities": {"speed": 7}}))
        with self.assertRaises(VectorBusy):
            await self.vector.refresh()
        self.vector.connection(False)
        new = self.vector.connection(False)
        self.vector.connection_ready(new)
        self.feed({"speed": 7, "on_off": "on"}, epoch=self.epoch)
        with self.assertRaises(VectorUnavailable):
            await task
        with self.assertRaises(VectorUnavailable):
            await self.vector.command({"capabilities": {"speed": 7}})
        self.assertEqual(len(self.sent), 1)

    async def test_refresh_ignores_old_wrong_topic_and_retained_packets(self):
        task = await self.start(self.vector.refresh())
        self.feed({"on_off": "on"}, timestamp=11)
        self.feed({"on_off": "on"}, topic="device/other/vector/mode")
        self.feed({"on_off": "on"}, retain=True)
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.feed({"on_off": "off"})
        await asyncio.wait_for(task, 1)
        self.assertEqual(self.sent[0][1], {"capabilities": {}})

    async def test_heat_fields_confirm_only_their_own_command(self):
        def settings(value, *, retain=False):
            self.now += 1
            self.vector.receive(
                SimpleNamespace(topic=self.vector.up, retain=retain, timestamp=self.now,
                                payload=json.dumps({"settings": {"heater_state": value}})),
                self.epoch,
            )

        settings("off")
        target = await self.start(self.vector.command({"capabilities": {"heat": 22}}))
        settings("off")
        self.feed({"heat": 21})
        await asyncio.sleep(0)
        self.assertFalse(target.done())
        self.feed({"heat": 22})
        await asyncio.wait_for(target, 1)
        self.assertEqual(self.vector.state.latest("settings", "heater_state").value, "off")

        self.ready.clear()
        heater = await self.start(self.vector.command({"settings": {"heater_state": "on"}}))
        self.feed({"heat": 22})
        settings("on", retain=True)
        await asyncio.sleep(0)
        self.assertFalse(heater.done())
        settings("on")
        await asyncio.wait_for(heater, 1)
        self.assertEqual([x[1] for x in self.sent],
                         [{"capabilities": {"heat": 22}}, {"settings": {"heater_state": "on"}}])

    async def test_user_command_waits_for_current_poll_and_beats_next_poll(self):
        refresh = await self.start(self.vector.refresh())
        self.ready.clear()
        change = asyncio.create_task(self.vector.command({"capabilities": {"speed": 7}}))
        await asyncio.sleep(0)
        self.assertFalse(change.done())
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(VectorBusy):
            await self.vector.command({"capabilities": {"speed": 1}})
        self.feed({"on_off": "on"})
        await asyncio.wait_for(refresh, 1)
        with self.assertRaises(VectorBusy):
            await self.vector.refresh()
        await asyncio.wait_for(self.ready.wait(), 1)
        self.feed({"speed": 7})
        await asyncio.wait_for(change, 1)
        self.assertEqual([x[1] for x in self.sent],
                         [{"capabilities": {}}, {"capabilities": {"speed": 7}}])

    async def test_waiting_user_command_is_never_replayed_after_epoch_change(self):
        refresh = await self.start(self.vector.refresh())
        change = asyncio.create_task(self.vector.command({"capabilities": {"speed": 7}}))
        await asyncio.sleep(0)
        self.vector.connection(False)
        new = self.vector.connection(True)
        self.feed({"on_off": "on"}, epoch=new)
        with self.assertRaises(VectorUnavailable):
            await asyncio.wait_for(refresh, 1)
        with self.assertRaises(VectorUnavailable):
            await asyncio.wait_for(change, 1)
        self.assertEqual([x[1] for x in self.sent], [{"capabilities": {}}])

    async def test_passive_partial_reply_needs_fresh_readback_without_resending_control(self):
        values = {"on_off": "on", "mode": "manual", "speed": 0}
        original_timeout = asyncio.timeout
        waits = iter((0.05, 0.9))

        with patch("custom_components.vakio_vector.vector_mqtt.asyncio.timeout",
                   side_effect=lambda _: original_timeout(next(waits))):
            task = await self.start(self.vector.command({"capabilities": values}))
            self.ready.clear()
            self.feed({"speed": 0, "stepper": 1})
            try:
                await asyncio.wait_for(self.ready.wait(), 1)
                self.assertEqual(self.sent[-1][1], {"capabilities": {}})
                self.feed({**values, "stepper": 1}, retain=True)
                self.feed({**values, "speed": 1, "stepper": 1})
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.feed({**values, "stepper": 1})
                await asyncio.wait_for(task, 1)
            finally:
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual([x[1] for x in self.sent], [{"capabilities": values}, {"capabilities": {}}])
        stats = self.vector.link_diagnostics()["counters"]
        self.assertEqual(stats["command_confirmed_by_refresh"], 1)
        self.assertEqual(stats["command_confirmed"], 1)

    async def test_passive_entering_readback_does_not_cross_mqtt_epoch(self):
        values = {"on_off": "on", "mode": "manual", "speed": 0}
        original_timeout = asyncio.timeout
        waits = iter((0.05, 0.9))
        with patch("custom_components.vakio_vector.vector_mqtt.asyncio.timeout",
                   side_effect=lambda _: original_timeout(next(waits))):
            task = await self.start(self.vector.command({"capabilities": values}))
            self.ready.clear()
            try:
                await asyncio.wait_for(self.ready.wait(), 1)
                self.vector.connection(False)
                epoch = self.vector.connection(True)
                self.feed({**values, "stepper": 1}, epoch=epoch)
                with self.assertRaises(VectorUnavailable):
                    await task
            finally:
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual([x[1] for x in self.sent], [{"capabilities": values}, {"capabilities": {}}])
        self.assertEqual(self.vector.link_diagnostics()["counters"]["command_confirmed"], 0)

    async def test_timeout_does_not_retry_and_releases_slot(self):
        original_timeout = asyncio.timeout
        with patch("custom_components.vakio_vector.vector_mqtt.asyncio.timeout", side_effect=lambda _: original_timeout(0.01)):
            with self.assertRaises(TimeoutError):
                await self.vector.command({"capabilities": {"speed": 7}})
            with self.assertRaises(TimeoutError):
                await self.vector.refresh()
        self.assertEqual(len(self.sent), 2)

    async def test_rejects_unproven_controls_before_publish(self):
        for command in [{"capabilities": {"stepper": 1}}, {"capabilities": {"speed": 0}},
                        {"capabilities": {"speed": True}},
                        {"settings": {"sens_co2": "on"}}]:
            with self.assertRaises(ValueError):
                await self.vector.command(command)
        self.assertEqual(self.sent, [])
