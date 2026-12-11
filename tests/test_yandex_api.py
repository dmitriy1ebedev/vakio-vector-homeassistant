"""Contract tests with synthetic Yandex responses. No cloud account is used."""
import json
import unittest

from custom_components.vakio_vector.yandex_api import (
    APIError, BASE, SPEEDS, YandexAPI, inventory_devices, parse_snapshot,
    percentage_for_speed, speed_for_percentage,
)

ID = "synthetic-ventilation-1"
TYPE = "devices.types.ventilation"


def cap(kind, instance, value, **extra):
    return {"type": "devices.capabilities." + kind, "retrievable": True,
            "parameters": {"instance": instance, **extra},
            "state": {"instance": instance, "value": value}}


def vector(speed="one", status="online"):
    return {"status": "ok", "id": ID, "type": TYPE, "state": status,
            "capabilities": [
                cap("on_off", "on", True),
                cap("mode", "fan_speed", speed, modes=[{"value": x} for x in SPEEDS]),
                cap("mode", "program", "supply_air", modes=[{"value": x} for x in ("auto", "supply_air")]),
                cap("mode", "thermostat", "fan_only", modes=[{"value": x} for x in ("heat", "fan_only")]),
                cap("range", "temperature", 10, range={"min": 5, "max": 30, "precision": 1}),
                cap("range", "brightness", 100, range={"min": 0, "max": 100, "precision": 5}),
            ],
            "properties": [{"type": "devices.properties.float", "retrievable": True,
                            "parameters": {"instance": "temperature", "unit": "unit.temperature.celsius"},
                            "state": {"instance": "temperature", "value": 4}}]}


def ack(value="DONE", identifier=ID):
    return {"status": "ok", "devices": [{"id": identifier, "capabilities": [
        {"type": "devices.capabilities.mode", "state": {"instance": "fan_speed", "action_result": {"status": value}}}]}]}


class Response:
    def __init__(self, status, result, headers=None):
        self.status = status
        self.result = result
        self.headers = headers or {}
        self.content = self

    async def iter_chunked(self, _):
        raw = json.dumps(self.result).encode()
        pivot = len(raw) // 2
        yield raw[:pivot]
        yield raw[pivot:]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


class Session:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)


async def user_granted_test_token():
    return "synthetic-oauth-token"


class YandexContractTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_vector_and_roundtrip_all_speeds(self):
        state = parse_snapshot(vector(), ID)
        self.assertEqual(state.speeds, SPEEDS)
        self.assertEqual(state.current_temperature, 4)
        self.assertEqual(state.ranges["temperature"], (5, 30, 1))
        self.assertEqual(state.values["program"], "supply_air")
        for speed in SPEEDS:
            percentage = percentage_for_speed(speed, SPEEDS)
            self.assertEqual(speed_for_percentage(percentage, SPEEDS), speed)
        self.assertEqual(speed_for_percentage(13, SPEEDS), "one")

    def test_inventory_filters_non_ventilation_and_disambiguates(self):
        d = {"devices": [{"id": ID, "type": TYPE, "name": "Ventilator"},
                         {"id": "second", "type": TYPE, "name": "Ventilator"},
                         {"id": "light", "type": "devices.types.light", "name": "Light"}]}
        found = inventory_devices(d)
        self.assertEqual(set(found), {ID, "second"})
        self.assertNotEqual(found[ID], found["second"])

    def test_offline_never_reports_cached_or_sends_values(self):
        state = parse_snapshot(vector(status="offline"), ID)
        self.assertFalse(state.online)
        self.assertIsNone(state.values["on"])
        self.assertIsNone(state.current_temperature)
        with self.assertRaises(APIError):
            state.action("on", True)

    def test_unadvertised_actions_and_values_are_refused(self):
        state = parse_snapshot(vector(), ID)
        for instance, value in (("temperature", 31), ("brightness", 99), ("fan_speed", "nine"), ("on", 1), ("bypass", True)):
            with self.subTest(instance=instance), self.assertRaises(ValueError):
                state.action(instance, value)

    async def test_exact_endpoint_no_redirect_and_bound_action_readback(self):
        session = Session(Response(200, ack()), Response(200, vector(speed="two")))
        client = YandexAPI(session, user_granted_test_token)
        result = await client.change(parse_snapshot(vector(), ID), {"fan_speed": "two"})
        self.assertEqual(result.values["fan_speed"], "two")
        self.assertEqual([(m, u) for m, u, _ in session.calls],
                         [("POST", BASE + "/devices/actions"), ("GET", BASE + "/devices/" + ID)])
        post = session.calls[0][2]
        self.assertFalse(post["allow_redirects"])
        self.assertEqual(post["json"]["devices"][0]["id"], ID)
        self.assertEqual(post["json"]["devices"][0]["actions"][0]["state"], {"instance": "fan_speed", "value": "two"})

    async def test_ack_alone_not_enough_no_replay(self):
        session = Session(Response(200, ack()), Response(200, vector(speed="one")))
        client = YandexAPI(session, user_granted_test_token)
        with self.assertRaises(APIError):
            await client.change(parse_snapshot(vector(), ID), {"fan_speed": "two"})
        self.assertEqual([x[0] for x in session.calls], ["POST", "GET"])

    async def test_wrong_device_or_failed_ack_is_not_success(self):
        for response in (ack("ERROR"), ack(identifier="another-device")):
            session = Session(Response(200, response))
            with self.assertRaises(APIError):
                await YandexAPI(session, user_granted_test_token).change(parse_snapshot(vector(), ID), {"fan_speed": "two"})
            self.assertEqual(len(session.calls), 1)

    async def test_retry_after_and_invalid_id(self):
        session = Session(Response(429, {}, {"Retry-After": "87"}))
        client = YandexAPI(session, user_granted_test_token)
        with self.assertRaises(ValueError):
            await client.read_device("../user/info")
        with self.assertRaises(APIError) as raised:
            await client.read_device(ID)
        self.assertEqual((raised.exception.status, raised.exception.retry_after), (429, 87))
        self.assertEqual(len(session.calls), 1)
        self.assertNotIn("synthetic-oauth-token", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
