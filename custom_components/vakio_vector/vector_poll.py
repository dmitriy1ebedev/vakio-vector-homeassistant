"""Read-only Vector refresh schedule for a single live MQTT subscription."""
from __future__ import annotations

import asyncio
import logging

from .vector_mqtt import VectorBusy, VectorUnavailable

_LOGGER = logging.getLogger(__name__)


async def _refresh_once(refresh):
    try:
        await refresh()
    except VectorBusy:
        return 5
    except TimeoutError:
        return 10
    except VectorUnavailable:
        return None
    except Exception as exc:
        _LOGGER.debug("Vector refresh could not publish (%s)", type(exc).__name__)
    return None


async def poll(refresh, *, sleep=asyncio.sleep):
    """Initial subscription grace, one quick retry, then a minute between cycles."""
    await sleep(2)
    while True:
        retry_delay = await _refresh_once(refresh)
        if retry_delay is not None:
            await sleep(retry_delay)
            await _refresh_once(refresh)
        await sleep(60)
