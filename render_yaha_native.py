#!/usr/bin/env python3
"""Build a one-device Alice profile routed through native Vector HA entities."""
import argparse
import json
import re

from math import ceil

SPEEDS = {label: ceil(step * 100 / 7) for step, label in
          enumerate(("one", "two", "three", "four", "five", "six", "seven"), start=1)}

_ENTITY = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+", re.ASCII)


def _entity(value, domain):
    if not _ENTITY.fullmatch(value) or not value.startswith(f"{domain}."):
        raise ValueError(f"Expected a {domain} entity ID")
    return value


def _call(action, entity, **data):
    return {"action": action, "target": {"entity_id": entity}, **({"data": data} if data else {})}


def _script(name, condition, on, off, valid):
    return {"alias": name, "mode": "single", "sequence": [
        {"if": [{"condition": "template", "value_template": valid}],
         "then": [{"if": [{"condition": "template", "value_template": condition}],
                   "then": [on], "else": [off]}],
         "else": [{"stop": "Invalid Vector bridge value", "error": True}]},
    ]}


def native_profile(*, fan, passive, damper, heater, target, key, name="Бризер", room=None):
    """Return one mergeable HA package; never change existing export filters."""
    fan = _entity(fan, "fan")
    passive, heater = _entity(passive, "switch"), _entity(heater, "switch")
    damper, target = _entity(damper, "sensor"), _entity(target, "number")
    if heater == passive or not re.fullmatch(r"[a-z0-9_]{1,48}", key):
        raise ValueError("Use distinct switches and a safe, unique bridge key")
    damper_script = f"vector_{key}_damper"
    heat_script = f"vector_{key}_heater"
    close_passive = {
        "if": [{"condition": "template",
                "value_template": "{{ is_state('" + passive + "', 'on') or "
                                  "is_state('" + damper + "', 'closed') }}"}],
        "then": [_call("switch.turn_off", passive)],
        "else": [{"stop": "Vector damper cannot close independently of active ventilation",
                  "error": True}],
    }
    return {
        "script": {
            damper_script: _script(
                f"{name}: заслонка", "{{ value | float(-1) == 100 }}",
                _call("switch.turn_on", passive), close_passive,
                "{{ value | float(-1) in [0, 100] }}",
            ),
            heat_script: _script(
                f"{name}: нагрев", "{{ mode == 'on' }}",
                _call("switch.turn_on", heater), _call("switch.turn_off", heater),
                "{{ mode in ['on', 'off'] }}",
            ),
        },
        "yandex_smart_home": {"entity_config": {fan: {
            "type": "devices.types.ventilation",
            "name": name,
            **({"room": room} if room else {}),
            # Report rejection to Alice before service dispatch; a script stop
            # alone can leave a caller thinking the request was accepted.
            "error_code_template": (
                "{%- set s = capability.state -%}"
                "{%- if capability.type == 'devices.capabilities.range' and s.instance == 'open' -%}"
                "{%- if s.relative | default(false) or s.value | float(-1) not in [0, 100] -%}"
                "INVALID_VALUE"
                "{%- elif s.value | float(-1) == 0 and not (is_state('" + passive + "', 'on') or "
                "is_state('" + damper + "', 'closed')) -%}"
                "NOT_SUPPORTED_IN_CURRENT_MODE"
                "{%- endif -%}{%- endif -%}"
            ),
            "modes": {
                "fan_speed": {mode: str(percent) for mode, percent in SPEEDS.items()},
                "ventilation_mode": {"auto": "smart", "supply_air": "manual"},
                "thermostat": {"fan_only": "off", "heat": "on"},
            },
            "custom_ranges": {
                "open": {
                    "state_template": (
                        "{% set s = states('" + damper + "') %}"
                        "{{ 100 if s == 'open' else 0 if s == 'closed' else none }}"
                    ),
                    "range": {"min": 0, "max": 100, "precision": 100},
                    "set_value": {"action": "script." + damper_script,
                                  "data": {"value": "{{ value }}"}},
                },
                "temperature": {
                    "state_entity_id": target,
                    "range": {"min": 5, "max": 30, "precision": 1},
                    "set_value": _call("number.set_value", target, value="{{ value | round(0) | int }}"),
                },
            },
            "custom_modes": {
                "ventilation_mode": {
                    "state_entity_id": fan, "state_attribute": "preset_mode",
                    "set_mode": _call("fan.turn_on", fan, preset_mode="{{ mode }}"),
                },
                "thermostat": {
                    "state_entity_id": heater,
                    "set_mode": {"action": "script." + heat_script, "data": {"mode": "{{ mode }}"}},
                },
            },
        }}},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("fan", "passive", "damper", "heater", "target", "key"):
        parser.add_argument("--" + argument, required=True)
    parser.add_argument("--name", default="Бризер")
    parser.add_argument("--room")
    print(json.dumps(native_profile(**vars(parser.parse_args())), ensure_ascii=False, indent=2))
