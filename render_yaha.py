#!/usr/bin/env python3
"""Render one VAKIO Vector entry for Yaha Cloud, not three devices."""
import argparse
import json
from render import render

SPEEDS = dict(zip(("one", "two", "three", "four", "five", "six", "seven"), (14, 28, 42, 57, 71, 85, 100)))


def yaha_entry(topic, device_id=None, name="Бризер", room=None):
    rows = render(topic, device_id)["mqtt"]
    fan = next(row["fan"]["default_entity_id"] for row in rows if "fan" in row)
    stem = fan.split(".", 1)[1]
    damper = f"sensor.{stem}_damper"
    heat_switch = f"switch.{stem}_heater"
    temperature = f"number.{stem}_heat"
    return {fan: {
        "type": "devices.types.ventilation",
        "name": name,
        **({"room": room} if room else {}),
        "modes": {
            "fan_speed": {mode: str(percent) for mode, percent in SPEEDS.items()},
            "ventilation_mode": {"auto": "smart", "supply_air": "manual"},
            "thermostat": {"fan_only": "off", "heat": "on"},
        },
        "custom_ranges": {
            "open": {
                "state_template": (
                    "{% set s = states('" + damper + "') %}"
                    "{{ 100 if s == 'Открыта' else 0 if s == 'Закрыта' else none }}"
                ),
                "range": {"min": 0, "max": 100, "precision": 100},
                "set_value": {
                    "action": "mqtt.publish",
                    "data": {
                        "topic": f"server/{topic}/vector/mode",
                        "payload": (
                            "{{ ({'capabilities': {'on_off':'on','mode':'manual','speed':0}}"
                            " if value | float(0) >= 50 else {'capabilities': {'on_off':'off'}}) | to_json }}"
                        ),
                    },
                },
            },
            "temperature": {
                "state_entity_id": temperature,
                "range": {"min": 5, "max": 30, "precision": 1},
                "set_value": {
                    "action": "number.set_value",
                    "target": {"entity_id": temperature},
                    "data": {"value": "{{ value | round(0) | int }}"},
                },
            },
        },
        "custom_modes": {
            "ventilation_mode": {
                "state_entity_id": fan,
                "state_attribute": "preset_mode",
                "set_mode": {
                    "action": "mqtt.publish",
                    "data": {
                        "topic": f"server/{topic}/vector/mode",
                        "payload": "{{ {'capabilities': {'on_off':'on','mode':mode}} | to_json }}",
                    },
                },
            },
            "thermostat": {
                "state_entity_id": heat_switch,
                "set_mode": {
                    "action": "mqtt.publish",
                    "data": {
                        "topic": f"server/{topic}/vector/mode",
                        "payload": "{{ {'settings': {'heater_state':mode}} | to_json }}",
                    },
                },
            },
        },
    }}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--topic", required=True)
    p.add_argument("--id")
    p.add_argument("--name", default="Бризер")
    p.add_argument("--room")
    a = p.parse_args()
    print(json.dumps({"yandex_smart_home": {"entity_config": yaha_entry(a.topic, a.id, a.name, a.room)}}, ensure_ascii=False, indent=2))
