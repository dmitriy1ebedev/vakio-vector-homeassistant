import asyncio
import json
from types import SimpleNamespace
import unittest

from custom_components.vakio_vector.diagnostics import async_get_config_entry_diagnostics
from custom_components.vakio_vector.vector_mqtt import VectorMqtt, VectorUnavailable


class LinkDiagnosticsTest(unittest.IsolatedAsyncioTestCase):
    async def test_lifecycle_and_histogram_free_redaction(self):
        clock = [100.0]
        published = asyncio.Event()

        async def publish(*args, **kwargs):
            published.set()

        vector = VectorMqtt("private_user_topic", publish, clock=lambda: clock[0])
        entry = SimpleNamespace(runtime_data=vector, data={"password": "do-not-export"})
        self.assertEqual(vector.link_diagnostics()["phase"], "mqtt_disconnected")
        epoch = vector.connection(False, subscribing=True)
        vector.subscription_failed(epoch - 1)
        vector.subscription_failed(epoch)
        self.assertEqual(vector.link_diagnostics()["phase"], "subscribing")
        vector.connection_ready(epoch)

        def message(payload, retain=False, packet_epoch=epoch):
            clock[0] += 1
            vector.receive(SimpleNamespace(topic=vector.up, retain=retain, timestamp=clock[0],
                                           payload=payload), packet_epoch)

        message(b'{"capabilities":{"on_off":"on"}}', retain=True)
        self.assertEqual(vector.link_diagnostics()["phase"], "awaiting_device_state")
        self.assertIsNone(vector.link_diagnostics()["last_live_packet_age_s"])
        message(b'bad-json')
        message(b'{"capabilities":{"on_off":"on"}}', packet_epoch=epoch - 1)
        message(b'{"capabilities":{"on_off":"on"}}')
        self.assertEqual(vector.link_diagnostics()["phase"], "ready")
        task = asyncio.create_task(vector.command({"capabilities":{"speed":2}}))
        await asyncio.wait_for(published.wait(), 1)
        message(b'{"capabilities":{"speed":2}}')
        await asyncio.wait_for(task, 1)
        clock[0] += 100
        d = await async_get_config_entry_diagnostics(None, entry)
        self.assertEqual(d["link"]["phase"], "device_state_stale")
        self.assertEqual(d["link"]["last_live_packet_age_s"], 100)
        self.assertEqual(d["link"]["last_confirmed_command_ms"], 1000)
        self.assertEqual(d["link"]["counters"]["live_packets"], 2)
        for key in ("command_confirmed", "ignored_packets", "invalid_packets", "subscription_errors"):
            self.assertEqual(d["link"]["counters"][key], 1)
        self.assertNotIn("private_user_topic", json.dumps(d))
        self.assertNotIn("do-not-export", json.dumps(d))
        self.assertNotIn("on_off", json.dumps(d))
        vector.connection(False)
        self.assertIsNone(vector.link_diagnostics()["last_live_packet_age_s"])
        self.assertEqual(vector.link_diagnostics()["phase"], "mqtt_disconnected")

    async def test_failed_command_is_not_confirmed(self):
        notified = asyncio.Event()
        async def publish(*_args, **_kwargs):
            notified.set()

        clock = [100.0]
        vector = VectorMqtt("test", publish, clock=lambda: clock[0])
        epoch = vector.connection(True)
        clock[0] += 1
        vector.receive(SimpleNamespace(topic=vector.up, retain=False, timestamp=clock[0],
                                       payload=b'{"capabilities":{"on_off":"on"}}'), epoch)
        task = asyncio.create_task(vector.command({"capabilities":{"speed":2}}))
        await asyncio.wait_for(notified.wait(), 1)
        vector.connection(False)
        with self.assertRaises(VectorUnavailable):
            await asyncio.wait_for(task, 1)
        counters = vector.link_diagnostics()["counters"]
        self.assertEqual((counters["command_confirmed"], counters["command_unconfirmed"]), (0, 1))
