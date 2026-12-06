"""Bind an unadvertised Vector accessory to native HA entities and services."""
import logging

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from homekit_accessory import make_accessory
from homekit_contract import FanProjection

_LOG = logging.getLogger(__name__)
_UNKNOWN = FanProjection(None, None, None, None)
_MODES = {"manual": 0, "smart": 1}


def _projection(fan, passive):
    if (fan is None or passive is None or fan.state not in ("on", "off")
            or passive.state not in ("on", "off")):
        return _UNKNOWN
    speed = fan.attributes.get("percentage")
    mode = _MODES.get(fan.attributes.get("preset_mode"))
    airing = passive.state == "on"
    if (type(speed) is not int or speed not in (0, 15, 29, 43, 58, 72, 86, 100)
            or mode is None or (fan.state == "off" and (speed != 0 or airing))
            or (airing and (speed != 0 or mode != 0))):
        return _UNKNOWN
    return FanProjection(speed > 0, speed, mode, airing)


@callback
def bind_accessory(hass, driver, name, entities, *, aid=None):
    """Call on the HA event loop; return the accessory and its cleanup callback."""
    active = True

    def snapshot():
        return _projection(hass.states.get(entities.fan), hass.states.get(entities.passive))

    def dispatch(action, data):
        # HAP may invoke the setter on a different thread from the HA event loop.
        hass.loop.call_soon_threadsafe(enqueue, action, dict(data))

    @callback
    def enqueue(action, data):
        if active:
            hass.async_create_task(run(action, data), "Vector HomeKit service")

    async def run(action, data):
        projection = snapshot()
        if not active or not accessory.available or projection != accessory.projection:
            return
        domain, service = action.split(".", 1)
        if domain == "fan" and service in {"turn_on", "turn_off", "set_percentage", "set_preset_mode"}:
            entity = entities.fan
        elif domain == "switch" and service in {"turn_on", "turn_off"}:
            entity = entities.passive
        else:
            return
        if data.get("entity_id") != entity:
            return
        try:
            await hass.services.async_call(domain, service, data, blocking=True)
        except Exception:
            _LOG.exception("Vector HomeKit service %s did not complete", action)

    accessory = make_accessory(driver, name, entities, dispatch, aid=aid)

    @callback
    def on_change(_event=None):
        if active:
            accessory.apply_projection(snapshot())

    unsubscribe = async_track_state_change_event(
        hass, (entities.fan, entities.passive), on_change
    )
    on_change()

    @callback
    def cleanup():
        nonlocal active
        if active:
            active = False
            unsubscribe()
            accessory.apply_projection(_UNKNOWN, notify=False)

    return accessory, cleanup
