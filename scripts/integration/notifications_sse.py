"""Run via stdin inside a disposable Compose notifications-service (see docs/notifications.md)."""
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import jwt
from notifications_app.repository import NotificationInput, NotificationRepository

if not os.environ["NOTIFICATIONS_DATABASE_URL"].endswith("/t3_sse_test") or not __debug__:
    raise SystemExit("Use the isolated test stack with assertions enabled")

repository = NotificationRepository(os.environ["NOTIFICATIONS_DATABASE_URL"])
url = f"http://gateway:{os.environ['TEST_GATEWAY_PORT']}/api/notifications/stream"
alice, bob = uuid4(), uuid4()


def open_stream(user, cursor=None, ttl=90):
    token = jwt.encode({"sub": str(user), "kind": "user", "exp": int(time.time()) + ttl},
                       os.environ["JWT_SECRET"], algorithm="HS256")
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream", "X-User-Id": str(bob)}
    if cursor is not None:
        headers["Last-Event-ID"] = cursor
    return urlopen(Request(f"{url}?userId={bob}", headers=headers), timeout=22)


def store(user):
    item = NotificationInput(event_id=str(uuid4()), recipient=user, channel="in-app", subject="test", body="test")
    assert repository.store(item) and not repository.store(item)
    return str(repository.list_for_recipient(user)[0].id)


def check_event(stream, expected):
    assert stream.readline() == f"id: {expected}\n".encode()
    assert stream.readline() == b"event: notification\n"
    data = stream.readline()
    assert data.startswith(b"data: ") and stream.readline() == b"\n"
    payload = json.loads(data[6:])
    assert payload["id"] == expected and payload["recipient"] == str(alice)
    assert set(payload) == {"id", "recipient", "channel", "subject", "body", "read", "created_at"}


preflight = Request(url, method="OPTIONS", headers={
    "Origin": "https://ui.example", "Access-Control-Request-Method": "GET",
    "Access-Control-Request-Headers": "Authorization, Last-Event-ID",
})
with urlopen(preflight, timeout=5) as response:
    assert response.headers["Access-Control-Allow-Origin"] == "https://ui.example"

with open_stream(alice) as response:
    assert response.status == 200 and response.headers.get_content_type() == "text/event-stream"
    assert response.headers["Cache-Control"] == "no-cache" and response.headers["X-Accel-Buffering"] == "no"
    assert response.readline() == b": heartbeat\n" and response.readline() == b"\n"
    foreign = store(bob)
    first = store(alice)
    check_event(response, first)
second = store(alice)
with open_stream(alice, first, ttl=5) as response:
    check_event(response, second)
    assert response.readline() == b""
for invalid in (foreign, str(uuid4()), "invalid", ""):
    try:
        open_stream(alice, invalid)
    except HTTPError as error:
        assert error.code == 400 and json.load(error) == {
            "status": "error", "code": "INVALID_EVENT_CURSOR", "message": "Invalid or unavailable event cursor"}
    else:
        raise AssertionError("Rejected cursor expected")
print("PASS CORS, SSE headers, heartbeat, live delivery, isolation, idempotency, replay, expiration, cursor errors")
