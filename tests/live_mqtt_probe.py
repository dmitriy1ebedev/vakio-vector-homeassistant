import asyncio
import json
import logging
from pathlib import Path
from time import monotonic

from homeassistant.components import mqtt
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import callback

from custom_components.vakio_vector.vector_ha_mqtt import async_bind
from custom_components.vakio_vector.vector_mqtt import VectorUnavailable

LOG = logging.getLogger(__name__)
CFG = Path("/config")
TOPIC = "device/lab_vector/vector/mode"
COMMAND = "server/lab_vector/vector/mode"

async def eventually(predicate, limit=15):
    async with asyncio.timeout(limit):
        while not predicate():
            await asyncio.sleep(.05)

async def run(hass):
    commands = asyncio.Queue()
    count = 0

    @callback
    def incoming(message):
        nonlocal count
        count += 1
        commands.put_nowait(json.loads(message.payload))

    async def state(fields, retain=False):
        await mqtt.async_publish(hass, TOPIC, json.dumps({"capabilities": fields}),
                                qos=0, retain=retain)

    def marker(name):
        (CFG / name).touch()

    async with asyncio.timeout(65):
        await eventually(lambda: mqtt.is_connected(hass))
        model_unsub = await mqtt.async_subscribe(hass, COMMAND, incoming, qos=0)
        await state({"on_off":"on", "mode":"manual", "speed":0,"stepper":1}, retain=True)
        vector, close = await async_bind(hass, "lab_vector")
        try:
            await eventually(lambda: vector.state.latest("capabilities", "on_off") is not None)
            assert not vector.state.online(now=monotonic(), max_age=90)
            assert vector.link_diagnostics()["phase"] == "awaiting_device_state"
            marker("PASS_retained_not_online")

            assert await commands.get() == {"capabilities": {}}
            await state({"on_off":"off", "stepper":3})
            await eventually(lambda: vector.state.online(now=monotonic(), max_age=90))
            await eventually(lambda: not vector.request_in_progress)
            marker("PASS_refresh")

            order = {"on_off":"on", "mode":"manual", "speed":0}
            motion = asyncio.create_task(vector.command({"capabilities": order}))
            assert await commands.get() == {"capabilities": order}
            await state(order | {"stepper":0})
            await eventually(lambda: vector.state.latest("capabilities", "stepper").value == 0)
            assert not motion.done()
            await state({"stepper":1})
            await motion
            marker("PASS_passive")

            pending = asyncio.create_task(vector.command({"capabilities":{"speed":7}}))
            assert await commands.get() == {"capabilities":{"speed":7}}
            marker("cut_broker")
            try:
                await pending
            except VectorUnavailable:
                assert vector.link_diagnostics()["phase"] == "mqtt_disconnected"
                marker("PASS_disconnect")
            else:
                raise AssertionError("command was not invalidated by disconnect")
            assert not vector.state.online(now=monotonic(), max_age=90)
            native_subscribe = mqtt.async_subscribe
            subscription_failures = 0

            async def fail_first_resubscribe(instance, topic, handler, **kwargs):
                nonlocal subscription_failures
                if topic == TOPIC and not subscription_failures:
                    subscription_failures += 1
                    raise RuntimeError("Simulated transient subscribe failure after broker restart")
                return await native_subscribe(instance, topic, handler, **kwargs)

            # This lab is a disposable HA process; inject one failure while the
            # actual broker reconnects and let the next call use the real API.
            mqtt.async_subscribe = fail_first_resubscribe
            try:
                marker("restore_broker")
                await eventually(lambda: mqtt.is_connected(hass))
                assert await commands.get() == {"capabilities": {}}
            finally:
                mqtt.async_subscribe = native_subscribe
            assert subscription_failures == 1
            assert count == 4, count
            epoch = vector.state.epoch
            await state({"on_off":"on", "mode":"manual", "speed":0,"stepper":1})
            await eventually(lambda: vector.state.online(now=monotonic(), max_age=90))
            await eventually(lambda: not vector.request_in_progress)
            assert vector.state.epoch == epoch
            marker("PASS_reconnect_no_replay")
            marker("PASS_retry_after_real_broker_restart")

            fresh_order = asyncio.create_task(vector.command({"capabilities":{"speed":2}}))
            assert await commands.get() == {"capabilities":{"speed":2}}
            await state({"speed":2})
            await fresh_order
            marker("PASS_fresh_command_after_reconnect")
            link = vector.link_diagnostics()
            assert link["phase"] == "ready" and link["counters"]["subscription_errors"] == 1
            assert link["counters"]["command_confirmed"] == 2 and link["counters"]["command_unconfirmed"] == 1
            assert type(link["last_confirmed_command_ms"]) is int
            assert link["last_live_power_age_s"] is not None
            marker("PASS_link_diagnostics_tracks_real_broker_cycle")

            passive = asyncio.create_task(vector.command({"capabilities": order}))
            assert await commands.get() == {"capabilities": order}
            # Firmware can report only the mover state and changing speed.
            await state({"speed":0,"stepper":1})
            assert await commands.get() == {"capabilities": {}}
            await state(order | {"speed":1,"stepper":1})
            await eventually(lambda: vector.state.latest("capabilities", "speed").value == 1)
            assert not passive.done()
            await state(order | {"stepper":1})
            await passive
            assert commands.empty()
            assert vector.link_diagnostics()["counters"]["command_confirmed_by_refresh"] == 1
            marker("PASS_passive_full_readback_no_second_control")
        finally:
            close()
            model_unsub()
    marker("ALL_PASS")

async def async_setup(hass, config):
    async def started(event):
        try:
            await run(hass)
        except Exception:
            LOG.exception("Vector isolated acceptance failed")
            (CFG / "FAIL").touch()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)
    return True
