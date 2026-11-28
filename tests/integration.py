"""Интеграционная проверка public API gateway. Запуск: python tests/integration.py."""
import json, time, uuid
import os
from http.client import RemoteDisconnected
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = os.getenv("BASE_URL", "http://localhost:18080")
def call(path, method="GET", body=None, extra=None):
    headers = {"Content-Type": "application/json"}
    if method == "POST": headers["Idempotency-Key"] = str(uuid.uuid4())
    headers.update(extra or {})
    req = Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=headers)
    for attempt in range(20):
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read() or b"{}")
        except HTTPError as error:
            if error.code != 503 or attempt == 19:
                return error.code, json.loads(error.read() or b"{}")
        except (URLError, RemoteDisconnected, ConnectionResetError, ConnectionRefusedError):
            if attempt == 19: raise
        time.sleep(.5)

def wait_status(path, expected):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        code, data = call(path)
        if code == 200 and data.get("status") == expected:
            return data
        time.sleep(.1)
    raise AssertionError(f"{path}: expected {expected}, got {code}: {data}")
def main():
    # Gateway способен запуститься на несколько секунд раньше зависимых сервисов.
    assert call("/health")[0] == 200
    _, team = call("/api/v1/teams", "POST", {"name":"Тестовая газовая бригада", "capability":"GAS"})
    _, incident = call("/api/v1/incidents", "POST", {"kind":"GAS_LEAK", "address":"ул. Тестовая, 1", "priority":"HIGH"})
    code, dispatch = call("/api/v1/dispatches", "POST", {"incidentId":incident["id"], "teamId":team["id"]})
    assert code == 202 and dispatch["status"] == "OFFERED"
    did = dispatch["id"]
    decision_code, decision = call(f"/api/v1/operations/{did}/decision", "POST", {"decision":"ACCEPT"})
    assert decision_code == 200, f"Не удалось принять задание: HTTP {decision_code}; ответ: {decision}"
    wait_status(f"/api/v1/dispatches/{did}", "CONFIRMED")
    wait_status(f"/api/v1/operations/{did}", "ACTIVE")
    assert call(f"/api/v1/operations/{did}/reports", "POST", {"type":"COMPLETED"})[0] == 200
    wait_status(f"/api/v1/incidents/{incident['id']}", "CLOSED")
    _, second = call("/api/v1/incidents", "POST", {"kind":"GAS_LEAK", "address":"ул. Тестовая, 2", "priority":"HIGH"})
    code, failed = call("/api/v1/dispatches", "POST", {"incidentId":second["id"], "teamId":team["id"]}, {"X-Demo-Fail-Operation":"true"})
    assert code == 202 and failed["status"] == "CANCELLED"
    _, teams = call("/api/v1/teams")
    assert next(item for item in teams["items"] if item["id"] == team["id"])["status"] == "AVAILABLE"
    print("OK: happy path, 3+ services, events and compensation verified")
if __name__ == "__main__": main()
