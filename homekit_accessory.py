"""Assemble a Vector HAP accessory; the caller owns HA routing and pairing."""
from dataclasses import dataclass

from homekit_contract import FanProjection, passive_action, target_mode_action


@dataclass(frozen=True)
class VectorEntities:
    fan: str
    passive: str

    def __post_init__(self):
        if not self.fan.startswith("fan.") or not self.passive.startswith("switch."):
            raise ValueError("Vector requires one fan and one passive switch")


def make_accessory(driver, name, entities, dispatch, *, aid=None):
    """Build one accessory without advertising it or opening a pairing socket.

    dispatch receives an HA service name and data. A successful dispatch is
    not a state acknowledgement; call apply_projection from fresh telemetry.
    """
    from pyhap.accessory import Accessory
    from pyhap.const import CATEGORY_FAN

    class VectorAccessory(Accessory):
        category = CATEGORY_FAN

        def __init__(self):
            super().__init__(driver, name, aid=aid)
            self.projection = FanProjection(None, None, None, None)
            self._confirmed = FanProjection(False, 0, 0, False)
            self.fan_service = self.add_preload_service(
                "Fanv2", ["CurrentFanState", "TargetFanState", "RotationSpeed"],
                unique_id="vector_fan",
            )
            self.passive_service = self.add_preload_service("Switch", unique_id="vector_passive")
            self.passive_service.display_name = "Passive ventilation"
            self.set_primary_service(self.fan_service)
            self.fan_service.add_linked_service(self.passive_service)
            self.active = self.fan_service.configure_char("Active", value=0)
            self.current = self.fan_service.configure_char("CurrentFanState", value=0)
            self.speed = self.fan_service.configure_char("RotationSpeed", value=0)
            self.mode = self.fan_service.configure_char("TargetFanState", value=0)
            self.passive = self.passive_service.configure_char("On", value=False)
            self.active.setter_callback = self._set_active
            self.speed.setter_callback = self._set_speed
            self.mode.setter_callback = self._set_mode
            self.passive.setter_callback = self._set_passive

        @property
        def available(self):
            p = self.projection
            return p.active is not None and p.passive is not None and p.target_mode is not None

        def apply_projection(self, projection, *, notify=True):
            self.projection = projection
            if self.available:
                self._confirmed = projection
                self._write_confirmed(notify=notify)

        def _write_confirmed(self, *, notify):
            p = self._confirmed
            self.active.set_value(int(p.active), should_notify=notify)
            self.current.set_value(2 if p.active else 0, should_notify=notify)
            self.speed.set_value(p.rotation_percent, should_notify=notify)
            self.mode.set_value(p.target_mode, should_notify=notify)
            self.passive.set_value(p.passive, should_notify=notify)

        def _confirmed_only(self):
            self._write_confirmed(notify=False)
            if not self.available:
                raise ValueError("Vector state unavailable")

        def _emit(self, entity, action, values=None):
            dispatch(action, {"entity_id": entity, **(values or {})})

        def _set_active(self, value):
            self._confirmed_only()
            if value and not self.projection.active:
                self._emit(entities.fan, "fan.turn_on", {"percentage": 15})
            elif not value and self.projection.active:
                self._emit(entities.fan, "fan.turn_off")

        def _set_speed(self, value):
            self._confirmed_only()
            value = int(round(value))
            if value > 0:
                if self.projection.active:
                    self._emit(entities.fan, "fan.set_percentage", {"percentage": value})
                else:
                    self._emit(entities.fan, "fan.turn_on", {"percentage": value})
            elif self.projection.active:
                self._emit(entities.fan, "fan.turn_off")

        def _set_mode(self, value):
            self._confirmed_only()
            action, payload = target_mode_action(value)
            self._emit(entities.fan, action, payload)

        def _set_passive(self, value):
            self._confirmed_only()
            action, payload = passive_action(bool(value))
            self._emit(entities.passive, action, payload)

    return VectorAccessory()
