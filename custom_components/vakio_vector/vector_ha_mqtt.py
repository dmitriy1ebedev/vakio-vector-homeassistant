"""Bind Vector transactions to the existing Home Assistant MQTT client."""
from __future__ import annotations

import asyncio

from .vector_mqtt import VectorMqtt
from .vector_poll import poll


async def async_bind(hass, topic, *, auto_poll=True):
    from homeassistant.components import mqtt
    from homeassistant.core import callback

    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise RuntimeError("Home Assistant MQTT is not configured")

    async def publish(*args, **kwargs):
        if not mqtt.is_connected(hass):
            raise RuntimeError("Home Assistant MQTT disconnected")
        await mqtt.async_publish(hass, *args, **kwargs)

    vector = VectorMqtt(topic, publish)
    active = None
    task = None
    poll_task = None
    closed = False

    async def subscribe(epoch):
        nonlocal active, poll_task

        @callback
        def received(message):
            vector.receive(message, epoch)

        unsub = await mqtt.async_subscribe(hass, vector.up, received, qos=0, encoding=None)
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
        epoch = vector.connection(False)
        if poll_task is not None:
            poll_task.cancel()
            poll_task = None
        if active is not None:
            active()
            active = None
        if task is not None and not task.done():
            task.cancel()
        task = hass.async_create_task(subscribe(epoch)) if connected else None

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

    return vector, close
