"""Public Yandex Smart Home API; no dependency on Yandex.Station credentials."""
from collections import Counter
import json
import re
from dataclasses import dataclass
from math import ceil, isfinite
from urllib.parse import quote

from aiohttp import ClientError

BASE = "https://api.iot.yandex.net/v1.0"
VIEW = "iot:view"
CONTROL = "iot:control"
DEVICE_TYPES = {"devices.types.ventilation", "devices.types.ventilation.fan"}
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
MAX_BODY = 2 * 1024 * 1024
SPEEDS = ("one", "two", "three", "four", "five", "six", "seven", "eight")
TYPE_OF = {
    "on": "on_off",
    "fan_speed": "mode",
    "program": "mode",
    "thermostat": "mode",
    "temperature": "range",
    "brightness": "range",
}


class APIError(RuntimeError):
    def __init__(self, status=0, retry_after=0):
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"Yandex Smart Home request failed ({status or 'unconfirmed'})")


def device_id(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError("Invalid Yandex device identifier")
    return value


def inventory_devices(data):
    """Return labels only for explicit owner selection, never bind by name."""
    devices = data.get("devices")
    if not isinstance(devices, list):
        raise APIError()
    matches, seen = {}, set()
    for item in devices:
        if not isinstance(item, dict) or item.get("type") not in DEVICE_TYPES:
            continue
        try:
            identifier = device_id(item.get("id"))
        except ValueError:
            continue
        if identifier in seen:
            raise APIError()
        seen.add(identifier)
        label = item.get("name")
        if isinstance(label, str) and label.strip() and len(label) <= 120 and label.isprintable():
            matches[identifier] = label
    counts = Counter(matches.values())
    return {i: (f"{n} ({i})" if counts[n] > 1 else n) for i, n in matches.items()}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _numeric(value):
    return (type(value) is int and abs(value) <= 10**12) or (type(value) is float and isfinite(value))


@dataclass
class Snapshot:
    identifier: str
    online: bool
    values: dict
    modes: dict
    ranges: dict
    current_temperature: float | None

    @property
    def speeds(self):
        return tuple(v for v in SPEEDS if v in self.modes.get("fan_speed", ()))

    def action(self, instance, value):
        if not self.online:
            raise APIError()
        if instance not in TYPE_OF:
            raise ValueError("Unadvertised Yandex capability")
        kind = TYPE_OF[instance]
        if kind == "on_off":
            valid = isinstance(value, bool) and type(self.values.get(instance)) is bool
        elif kind == "mode":
            valid = isinstance(value, str) and value in self.modes.get(instance, ())
        else:
            minimum, maximum, step = self.ranges.get(instance, (0, -1, 0))
            valid = _numeric(value) and step > 0 and minimum <= value <= maximum
            if valid:
                k = (value - minimum) / step
                valid = abs(k - round(k)) < 1e-8
        if not valid:
            raise ValueError("Unadvertised Yandex capability value")
        return {"type": "devices.capabilities." + kind, "state": {"instance": instance, "value": value}}


def parse_snapshot(doc, expected):
    if doc.get("id") != expected or doc.get("type") not in DEVICE_TYPES:
        raise APIError()
    values, modes, ranges = {}, {}, {}
    properties = doc.get("properties")
    capabilities = doc.get("capabilities")
    if not isinstance(capabilities, list) or not isinstance(properties, list):
        raise APIError()
    online = doc.get("state") == "online"
    seen = set()
    for item in capabilities:
        item = _mapping(item)
        params, state = _mapping(item.get("parameters")), _mapping(item.get("state"))
        kind = item.get("type")
        instance = params.get("instance") or state.get("instance")
        if kind == "devices.capabilities.on_off" and not instance:
            instance = "on"
        if not isinstance(instance, str) or instance not in TYPE_OF or kind != "devices.capabilities." + TYPE_OF[instance]:
            continue
        if instance in seen:
            raise APIError()
        seen.add(instance)
        val = state.get("value") if online and item.get("retrievable") is True and state.get("instance") == instance else None
        mode_list = params.get("modes")
        if TYPE_OF[instance] == "mode" and isinstance(mode_list, list):
            modes[instance] = tuple(dict.fromkeys(v for o in mode_list if isinstance(v := _mapping(o).get("value"), str)))
            if val not in modes[instance]:
                val = None
        elif TYPE_OF[instance] == "range":
            ran = _mapping(params.get("range"))
            low, high, step = ran.get("min"), ran.get("max"), ran.get("precision")
            if all(_numeric(v) for v in (low, high, step)) and low < high and step > 0:
                ranges[instance] = (low, high, step)
                if not _numeric(val) or not low <= val <= high:
                    val = None
            else:
                val = None
        elif TYPE_OF[instance] == "on_off" and type(val) is not bool:
            val = None
        values[instance] = val

    temperature = None
    if online:
        for item in properties:
            item = _mapping(item)
            state = _mapping(item.get("state"))
            if (item.get("type") == "devices.properties.float" and item.get("retrievable") is True
                    and state.get("instance") == "temperature" and _numeric(state.get("value"))
                    and _mapping(item.get("parameters")).get("unit") == "unit.temperature.celsius"):
                temperature = state["value"]
                break
    return Snapshot(expected, online, values, modes, ranges, temperature)


def speed_for_percentage(percentage, speeds):
    if type(percentage) is not int or not 1 <= percentage <= 100 or not speeds:
        raise ValueError("Invalid or unavailable ventilation speed")
    # Nearest supported step: HomeKit may round 12.5% to 13% for eight speeds.
    step = (percentage * len(speeds) + 50) // 100
    return speeds[max(1, step) - 1]


def percentage_for_speed(speed, speeds):
    # HA's integer percentage must round-trip to the same discrete step.
    return ceil((speeds.index(speed) + 1) * 100 / len(speeds)) if speed in speeds else None


class YandexAPI:
    def __init__(self, session, get_token):
        self._session = session
        self._get_token = get_token

    async def inventory(self):
        return inventory_devices(await self._request("GET", "/user/info"))

    async def read_device(self, identifier):
        identifier = device_id(identifier)
        return parse_snapshot(await self._request("GET", "/devices/" + quote(identifier, safe="")), identifier)

    async def change(self, previous, values):
        if not values:
            raise ValueError("Empty action")
        identifier = device_id(previous.identifier)
        actions = [previous.action(k, v) for k, v in values.items()]
        doc = await self._request("POST", "/devices/actions",
                                  {"devices": [{"id": identifier, "actions": actions}]})
        entries = doc.get("devices")
        if not isinstance(entries, list) or len(entries) != 1 or _mapping(entries[0]).get("id") != identifier:
            raise APIError()
        caps = entries[0].get("capabilities")
        if not isinstance(caps, list) or len(caps) != len(actions):
            raise APIError()
        acks = set()
        for item in caps:
            item = _mapping(item)
            state = _mapping(item.get("state"))
            pair = (item.get("type"), state.get("instance"))
            if not all(isinstance(part, str) for part in pair):
                raise APIError()
            if _mapping(state.get("action_result")).get("status") != "DONE":
                raise APIError()
            acks.add(pair)
        if acks != {(a["type"], a["state"]["instance"]) for a in actions}:
            raise APIError()
        # Read back once. ACK alone is not device state; do not retry an uncertain POST.
        updated = await self.read_device(identifier)
        if not updated.online or any(updated.values.get(k) != v for k, v in values.items()):
            raise APIError()
        return updated

    async def _request(self, method, path, body=None):
        token = await self._get_token()
        if not isinstance(token, str) or not token or len(token) > 4096 or any(c.isspace() for c in token):
            raise APIError(401)
        try:
            async with self._session.request(method, BASE + path, headers={"Authorization": "Bearer " + token},
                                             json=body, timeout=12, allow_redirects=False) as response:
                if response.status != 200:
                    raw = response.headers.get("Retry-After", "")
                    retry = min(int(raw), 900) if raw.isascii() and raw.isdigit() and len(raw) <= 6 else 0
                    raise APIError(response.status, retry)
                output = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    output.extend(chunk)
                    if len(output) > MAX_BODY:
                        raise APIError()
                doc = json.loads(output)
        except (ClientError, TimeoutError, ValueError, UnicodeError):
            raise APIError() from None
        if not isinstance(doc, dict) or doc.get("status") != "ok":
            raise APIError()
        return doc
