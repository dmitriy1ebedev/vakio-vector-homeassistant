import asyncio
import unittest
from unittest.mock import AsyncMock

from custom_components.vakio_vector.vector_mqtt import VectorBusy, VectorUnavailable
from custom_components.vakio_vector.vector_poll import poll


class PollTests(unittest.IsolatedAsyncioTestCase):
    async def assert_schedule(self, outcomes, expected_delays):
        refresh = AsyncMock(side_effect=outcomes)
        delays = []

        async def sleep(seconds):
            delays.append(seconds)
            if len(delays) == len(expected_delays):
                raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await poll(refresh, sleep=sleep)
        self.assertEqual(delays, expected_delays)
        self.assertEqual(refresh.await_count, len(expected_delays) - 1)

    async def test_regular_read_has_startup_grace_and_pause(self):
        await self.assert_schedule([None, None], [2, 60, 60])

    async def test_busy_retries_once_without_a_queue(self):
        await self.assert_schedule([VectorBusy(), VectorBusy(), None],
                                   [2, 5, 60, 60])

    async def test_timeout_retries_once_and_then_slows_down(self):
        await self.assert_schedule([TimeoutError(), TimeoutError(), None],
                                   [2, 10, 60, 60])

    async def test_disconnect_does_not_trigger_a_fast_retry(self):
        await self.assert_schedule([VectorUnavailable(), None], [2, 60, 60])

    async def test_publish_failure_does_not_spin(self):
        await self.assert_schedule([RuntimeError("unavailable"), None], [2, 60, 60])
