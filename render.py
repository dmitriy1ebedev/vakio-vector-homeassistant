#!/usr/bin/env python3
"""Render a Home Assistant MQTT package for a locally connected VAKIO Vector."""
import argparse
import json
import re
from pathlib import Path

TEMPLATE = Path(__file__).with_name("entities.json")
TOPIC = re.compile(r"[A-Za-z0-9_-]{1,48}\Z")
IDENT = re.compile(r"[a-z0-9_]{1,48}\Z")


def render(topic, device_id=None, name="VAKIO Vector", poll=False):
    if not TOPIC.fullmatch(topic):
        raise ValueError("topic must be one MQTT segment: letters, digits, underscore or hyphen")
    device_id = device_id or topic.lower().replace("-", "_")
    if not IDENT.fullmatch(device_id):
        raise ValueError("device ID must contain only lowercase letters, digits and underscore")
    if not 1 <= len(name.strip()) <= 80:
        raise ValueError("device name must be 1–80 characters")
    replacements = {
        "device/vakio_vector/vector/mode": f"device/{topic}/vector/mode",
        "server/vakio_vector/vector/mode": f"server/{topic}/vector/mode",
    }

    def replace(x):
        if isinstance(x, str):
            return replacements.get(x, x.replace("vakio_vector", device_id))
        if isinstance(x, list):
            return [replace(v) for v in x]
        if isinstance(x, dict):
            return {k: replace(v) for k, v in x.items()}
        return x

    result = {"mqtt": []}
    for row in json.loads(TEMPLATE.read_text(encoding="utf-8")):
        data = replace(row["obj"])
        data["device"]["name"] = name.strip()
        result["mqtt"].append({row["eid"].split(".", 1)[0]: data})

    if poll:
        result["automation"] = [
            {
                "id": f"{device_id}_mqtt_status_refresh",
                "alias": f"{name}: обновить состояние",
                "mode": "single",
                "triggers": [
                    {"trigger": "homeassistant", "event": "start"},
                    {"trigger": "time_pattern", "minutes": "/1"},
                ],
                "actions": [
                    {
                        "action": "mqtt.publish",
                        "data": {
                            "topic": replacements["server/vakio_vector/vector/mode"],
                            "payload": '{"capabilities":{}}',
                            "qos": 1,
                            "retain": False,
                        },
                    }
                ],
            }
        ]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", required=True, help="MQTT topic entered on the device")
    parser.add_argument("--id", help="stable Home Assistant identifier; defaults to normalized topic")
    parser.add_argument("--name", default="VAKIO Vector", help="device display name")
    parser.add_argument("--poll", action="store_true", help="refresh state at HA startup and once per minute")
    args = parser.parse_args()
    try:
        package = render(args.topic, args.id, args.name, args.poll)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(package, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
