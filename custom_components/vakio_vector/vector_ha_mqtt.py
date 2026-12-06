"""Bind Vector transactions to the existing Home Assistant MQTT client."""
from __future__ import annotations

import asyncio
import logging

from .vector_mqtt import VectorMqtt, VectorUnavailable
from .vector_poll import poll

_LOGGER = logging.getLogger(__name__)


async def async_bind(hass, topic, *, auto_poll=True, retry_sleep=asyncio.sleep):
    from homeassistant.components import mqtt
    from homeassistant.core import callback

    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise RuntimeError("Home Assistant MQTT is not configured")

    async def publish(*args, **kwargs):
        if not mqtt.is_connected(hass):
            raise VectorUnavailable("Home Assistant MQTT disconnected")
        await mqtt.async_publish(hass, *args, **kwargs)

    vector = VectorMqtt(topic, publish)
    active = None
    task = None
    poll_task = None
    closed = False
    started = False

    async def subscribe(epoch, *, retry):
        nonlocal active, poll_task

        @callback
        def received(message):
            vector.receive(message, epoch)

        delay = 1
        while True:
            if closed or epoch != vector.state.epoch:
                return
            try:
                unsub = await mqtt.async_subscribe(hass, vector.up, received, qos=0, encoding=None)
                break
            except Exception as err:
                vector.subscription_failed(epoch)
                if not retry:
                    raise
                # The MQTT transport may still be connected after a failed
                # subscription. Retry only this read-side setup, not commands.
                _LOGGER.debug("Vector MQTT subscription retry in %ss (%s)", delay, type(err).__name__)
                await retry_sleep(delay)
                delay = min(delay * 2, 30)
        if closed or epoch != vector.state.epoch:
            unsub()
            return
        active = unsub
        vector.connection_ready(epoch)
        if auto_poll:
            poll_task = hass.async_create_background_task(
                poll(vector.refresh), f"Vector MQTT refresh: {topic}", eager_start=False,
            )

    @callback
    def changed(connected):
        nonlocal active, task, poll_task
        if closed:
            return
        epoch = vector.connection(False, subscribing=connected)
        if poll_task is not None:
            poll_task.cancel()
            poll_task = None
        if active is not None:
            active()
            active = None
        if task is not None and not task.done():
            task.cancel()
        task = hass.async_create_task(subscribe(epoch, retry=started)) if connected else None

    remove_listener = mqtt.async_subscribe_connection_status(hass, changed)
    changed(mqtt.is_connected(hass))
    try:
        while task is not None:
            startup = task
            result, = await asyncio.gather(startup, return_exceptions=True)
            if task is not startup:
                continue  # connection switched while initial subscription was pending
            if isinstance(result, BaseException):
                raise result
            break
    except BaseException:
        remove_listener()
        changed(False)
        raise

    @callback
    def close():
        nonlocal closed
        if not closed:
            remove_listener()
            changed(False)
            closed = True

    started = True
    return vector, close
