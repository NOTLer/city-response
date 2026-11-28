"""Unit-тесты правил маршрутизации интеграционных событий."""
import importlib.util
import pathlib
import unittest

MODULE = pathlib.Path(__file__).parents[1] / "app.py"
SPEC = importlib.util.spec_from_file_location("city_platform", MODULE)
platform = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(platform)

class EventRoutingTests(unittest.TestCase):
    def test_accept_is_delivered_to_dispatch(self):
        self.assertEqual(platform.event_targets("operation.accepted"), ["notification"])

    def test_confirm_is_delivered_to_operation_and_notification(self):
        self.assertEqual(platform.event_targets("dispatch.confirmed"), ["operation", "notification"])

    def test_complete_closes_incident_and_notifies(self):
        self.assertEqual(platform.event_targets("dispatch.completed"), ["incident", "notification"])

    def test_unknown_event_has_no_subscribers(self):
        self.assertEqual(platform.event_targets("unknown.event"), [])


# Each CI matrix entry checks the business logic of its own service.
import os
import tempfile
from unittest.mock import patch

class Handler:
    def __init__(self, path, body=None, headers=None):
        self.path = path
        self.payload = body
        self.headers = headers or {"Idempotency-Key": "unit-key"}
        self.response = None
    def body(self): return self.payload
    def reply(self, code, data=None, typ="application/json"):
        self.response = (code, data, typ)

class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.role = patch.object(platform, "ROLE", os.getenv("TEST_SERVICE", "incident"))
        self.data = patch.object(platform, "DATA", self.temp.name)
        self.role.start(); self.data.start()
        if hasattr(platform.LOCAL, "connection"):
            platform.LOCAL.connection.close()
            del platform.LOCAL.connection
    def tearDown(self):
        if hasattr(platform.LOCAL, "connection"):
            platform.LOCAL.connection.close()
            del platform.LOCAL.connection
        self.data.stop(); self.role.stop(); self.temp.cleanup()
    def test_service_behavior(self):
        role = platform.ROLE
        if role == "incident":
            h = Handler("/api/v1/incidents", {"kind":"GAS_LEAK", "address":"Test 1", "priority":"HIGH"})
            with patch.object(platform, "event"):
                platform.business(h, "POST")
                self.assertEqual(h.response[0], 201)
                incident = h.response[1]
                self.assertEqual(incident["status"], "OPEN")
                platform.business(h, "POST")
                self.assertEqual(h.response[1]["id"], incident["id"])
        elif role == "resource":
            platform.put({"id":"team", "status":"AVAILABLE"})
            h = Handler("/internal/v1/reservations", {"dispatchId":"d", "teamId":"team"})
            platform.business(h, "POST")
            self.assertEqual(h.response[0], 201)
            platform.business(h, "POST")
            self.assertEqual(h.response[0], 409)
            platform.business(Handler("/internal/v1/reservations/d/release", {}), "POST")
            self.assertEqual(platform.get("team")["status"], "AVAILABLE")
        elif role == "dispatch":
            h = Handler("/api/v1/dispatches", {"incidentId":"i", "teamId":"t"})
            with patch.object(platform, "request", side_effect=[(201,{}),(503,{}),(200,{}),(200,{})]) as request, patch.object(platform, "event") as event:
                platform.business(h, "POST")
                self.assertEqual(h.response[1]["status"], "CANCELLED")
                self.assertTrue(request.call_args_list[-1].args[0].endswith("/release"))
                self.assertEqual(event.call_args.args[0], "dispatch.cancelled")
        elif role == "operation":
            platform.put({"id":"d", "status":"OFFERED", "teamId":"t"})
            h = Handler("/api/v1/operations/d/decision", {"decision":"ACCEPT"})
            with patch.object(platform, "event") as event:
                platform.business(h, "POST")
                self.assertEqual(h.response[1]["status"], "ACCEPTED")
                self.assertEqual(event.call_args.args[0], "operation.accepted")
                platform.business(h, "POST")
                self.assertEqual(h.response[0], 409)
        elif role == "notification":
            h = Handler("/events", {"type":"dispatch.confirmed", "payload":{"eventId":"e", "dispatchId":"d"}})
            platform.business(h, "POST")
            platform.business(h, "POST")
            self.assertTrue(h.response[1]["duplicate"])
            self.assertEqual(len(platform.all_records()), 1)
        else:
            self.fail(f"Unknown TEST_SERVICE: {role}")

if __name__ == "__main__": unittest.main()
