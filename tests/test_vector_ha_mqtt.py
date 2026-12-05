import asyncio
import sys
import unittest
from time import monotonic
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from custom_components.vakio_vector.vector_ha_mqtt import async_bind
from custom_components.vakio_vector.vector_mqtt import VectorUnavailable


class HomeAssistantBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_rebinds_and_unload_unsubscribes(self):
        callbacks, removed, published = [], [], []
        status = True
        listener = None

        async def ready(_hass):
            return True

        async def subscribe(_hass, topic, callback, *, qos, encoding):
            self.assertEqual((topic, qos, encoding), ("device/unit/vector/mode", 0, None))
            callbacks.append(callback)
            return lambda: removed.append(callback)

        async def publish(_hass, topic, payload, **kw):
            published.append((topic, payload, kw))

        def connection_status(_hass, handler):
            nonlocal listener
            listener = handler
            return lambda: removed.append(handler)

        package = ModuleType("homeassistant.components")
        package.mqtt = SimpleNamespace(
            async_wait_for_mqtt_client=ready, is_connected=lambda _hass: status,
            async_subscribe=subscribe, async_publish=publish,
            async_subscribe_connection_status=connection_status,
        )
        polls = []

        def background(coro, name, *, eager_start):
            self.assertFalse(eager_start)
            self.assertIn("unit", name)
            polls.append(asyncio.create_task(coro))
            return polls[-1]

        with patch.dict(sys.modules, {"homeassistant": ModuleType("homeassistant"),
                                    "homeassistant.components": package,
                                    "homeassistant.core": SimpleNamespace(callback=lambda f: f)}):
            vector, close = await async_bind(
                SimpleNamespace(async_create_task=asyncio.create_task,
                                async_create_background_task=background), "unit")
        self.assertEqual(len(polls), 1)
        self.addCleanup(close)
        initial = callbacks[0]
        status = False
        listener(False)
        with self.assertRaises(VectorUnavailable):
            await vector.refresh()
        status = True
        listener(True)
        await asyncio.sleep(0)
        self.assertIn(initial, removed)

        def state_message():
            return SimpleNamespace(topic=vector.up, retain=False, timestamp=monotonic(),
                                   payload=b'{"capabilities":{"on_off":"on"}}')
        initial(state_message())
        self.assertFalse(vector.state.online(now=monotonic(), max_age=90))
        refresh = asyncio.create_task(vector.refresh())
        await asyncio.sleep(0)
        callbacks[-1](state_message())
        await asyncio.wait_for(refresh, 1)
        self.assertEqual(published, [(vector.down, '{"capabilities":{}}',
                                      {"qos": 0, "retain": False})])
        close()
        self.assertIn(callbacks[-1], removed)
        self.assertIn(listener, removed)
        self.assertEqual(len(polls), 2)
        await asyncio.gather(*polls, return_exceptions=True)
        self.assertTrue(all(task.cancelled() for task in polls))
        with self.assertRaises(VectorUnavailable):
            await vector.refresh()
