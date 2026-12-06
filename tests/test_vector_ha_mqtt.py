import asyncio
import sys
import unittest
from time import monotonic
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from custom_components.vakio_vector.vector_ha_mqtt import async_bind
from custom_components.vakio_vector.vector_mqtt import VectorUnavailable


class HomeAssistantBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_resubscribe_failure_recovers_without_second_reconnect(self):
        connected = True
        failures = 0
        callbacks = []
        removed = []
        delays = []
        listener = None

        async def ready(_hass):
            return True

        async def mqtt_subscribe(_hass, topic, callback, **_kw):
            nonlocal failures
            if failures:
                failures -= 1
                raise RuntimeError("temporary subscribe failure")
            callbacks.append(callback)
            return lambda: removed.append(callback)

        def status(_hass, handler):
            nonlocal listener
            listener = handler
            return lambda: removed.append(handler)

        async def retry_sleep(delay):
            delays.append(delay)
            await asyncio.sleep(0)

        module = ModuleType("homeassistant.components")
        module.mqtt = SimpleNamespace(
            async_wait_for_mqtt_client=ready, is_connected=lambda _h: connected,
            async_subscribe=mqtt_subscribe, async_subscribe_connection_status=status,
        )
        with patch.dict(sys.modules, {"homeassistant": ModuleType("homeassistant"),
                                    "homeassistant.components": module,
                                    "homeassistant.core": SimpleNamespace(callback=lambda f: f)}):
            vector, close = await async_bind(SimpleNamespace(async_create_task=asyncio.create_task),
                                             "unit", auto_poll=False, retry_sleep=retry_sleep)
            try:
                connected = False
                listener(False)
                failures = 2
                connected = True
                listener(True)
                for _ in range(10):
                    if len(callbacks) == 2:
                        break
                    await asyncio.sleep(0)
                self.assertEqual(delays, [1, 2])
                self.assertEqual(len(callbacks), 2)
                self.assertIn(callbacks[0], removed)
                callbacks[-1](SimpleNamespace(topic=vector.up, retain=False, timestamp=monotonic(),
                                             payload=b'{"capabilities":{"on_off":"on"}}'))
                self.assertTrue(vector.state.online(now=monotonic(), max_age=90))
            finally:
                close()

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
