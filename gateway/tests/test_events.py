import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api.routes.events import format_sse_event, stream_events
from app.core.config import Settings, settings
from app.events.contracts import EventEnvelope
from app.events.hub import EventHub
from app.events.runtime import EventRuntime, build_event_runtime
from app.events.source import MockEventSource, RabbitMQEventSource
from app.main import app
from app.observability.logging import get_logger


JWT_SECRET = "test-only-events-secret-123456789"


def event_payload(
    event_id: str,
    *,
    event_type: str = "video.uploaded",
    correlation_id: str = "correlation-1",
) -> dict[str, Any]:
    return {
        "id": event_id,
        "type": event_type,
        "version": 1,
        "timestamp": "2026-12-09T12:00:00Z",
        "correlationId": correlation_id,
        "causationId": "command-1",
        "source": "module2",
        "payload": {"contentId": "content-1"},
    }


def run(coroutine):
    return asyncio.run(coroutine)


def create_token() -> str:
    return jwt.encode(
        {
            "sub": "timeline-user",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        JWT_SECRET,
        algorithm="HS256",
    )


def request_for_stream() -> Request:
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/events/stream",
            "raw_path": b"/api/events/stream",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "root_path": "",
        },
        receive,
    )


def test_event_envelope_validates_contract_and_preserves_unknown_fields():
    event = EventEnvelope.model_validate(
        {
            **event_payload("event-1"),
            "traceState": "vendor-data",
        }
    )

    serialized = event.model_dump(by_alias=True, exclude_none=True)

    assert serialized["correlationId"] == "correlation-1"
    assert serialized["causationId"] == "command-1"
    assert serialized["traceState"] == "vendor-data"
    assert event.timestamp_datetime.tzinfo is not None


@pytest.mark.parametrize(
    "field",
    ["id", "type", "timestamp", "correlationId", "source"],
)
def test_event_envelope_rejects_missing_required_fields(field):
    payload = event_payload("event-1")
    payload.pop(field)

    with pytest.raises(ValueError):
        EventEnvelope.model_validate(payload)


def test_event_hub_fans_out_filters_deduplicates_and_replays():
    async def scenario():
        hub = EventHub(replay_size=4)
        first = await hub.publish(event_payload("event-1", correlation_id="a"))
        duplicate = await hub.publish(event_payload("event-1", correlation_id="a"))
        await hub.publish(event_payload("event-2", correlation_id="b"))

        filtered = await hub.subscribe(correlation_id="a")
        replay = await hub.subscribe(last_event_id="event-1")
        await hub.publish(event_payload("event-3", correlation_id="a"))

        filtered_event = await filtered.get()
        replay_event = await replay.get()
        await hub.unsubscribe(filtered)
        await hub.unsubscribe(replay)
        return first, duplicate, filtered_event, replay_event

    first, duplicate, filtered_event, replay_event = run(scenario())

    assert first is True
    assert duplicate is False
    assert filtered_event.id == "event-3"
    assert replay_event.id == "event-2"


def test_event_hub_replays_available_window_when_last_id_expired():
    async def scenario():
        hub = EventHub(replay_size=2)
        await hub.publish(event_payload("event-1"))
        await hub.publish(event_payload("event-2"))
        await hub.publish(event_payload("event-3"))
        subscription = await hub.subscribe(last_event_id="event-1")
        first = await subscription.get()
        second = await subscription.get()
        await hub.unsubscribe(subscription)
        return first, second

    first, second = run(scenario())

    assert first.id == "event-2"
    assert second.id == "event-3"


def test_mock_source_emits_compatible_events():
    async def scenario():
        hub = EventHub()
        source = MockEventSource(hub)
        await source.start()
        await source.emit(event_payload("mock-event"))
        subscription = await hub.subscribe(last_event_id="mock-event")
        await source.emit(event_payload("mock-event-2"))
        event = await subscription.get()
        await source.stop()
        await hub.unsubscribe(subscription)
        return event

    event = run(scenario())

    assert event.id == "mock-event-2"
    assert event.source == "module2"


def test_rabbitmq_source_requires_injected_url():
    with pytest.raises(ValueError, match="RABBITMQ_URL"):
        RabbitMQEventSource(
            EventHub(),
            url="",
            exchange_name="pubtube.events",
            queue_name="pubtube.gateway.module4",
            routing_keys=("video.uploaded",),
            prefetch_count=10,
            reconnect_seconds=1,
        )


def test_rabbitmq_source_acknowledges_valid_and_rejects_invalid_envelopes():
    class FakeMessage:
        def __init__(self, body: bytes):
            self.body = body
            self.acked = False
            self.rejected: list[bool] = []

        async def ack(self):
            self.acked = True

        async def reject(self, *, requeue: bool):
            self.rejected.append(requeue)

    async def scenario():
        hub = EventHub()
        source = RabbitMQEventSource(
            hub,
            url="amqp://injected.example/vhost",
            exchange_name="pubtube.events",
            queue_name="pubtube.gateway.module4",
            routing_keys=("video.uploaded",),
            prefetch_count=10,
            reconnect_seconds=1,
        )
        valid = FakeMessage(json.dumps(event_payload("rabbit-event")).encode())
        invalid = FakeMessage(b'{"id":"invalid"}')
        await source._on_message(valid)
        await source._on_message(invalid)
        subscription = await hub.subscribe(last_event_id="rabbit-event")
        await hub.unsubscribe(subscription)
        return valid, invalid

    valid, invalid = run(scenario())

    assert valid.acked is True
    assert valid.rejected == []
    assert invalid.acked is False
    assert invalid.rejected == [False]


def test_mock_notifications_are_independent_of_sse_replay():
    async def scenario():
        runtime = build_event_runtime(
            Settings(EVENTS_SOURCE="mock", EVENTS_REPLAY_SIZE=1)
        )
        await runtime.start()
        try:
            notify = event_payload("notify-1", event_type="notify.team")
            await asyncio.gather(runtime.source.emit(notify), runtime.source.emit(notify))
            await runtime.source.emit(event_payload("publish-1", event_type="publish.completed"))
            await runtime.source.emit(notify)
            for index, event_type in enumerate(
                ("video.uploaded", "notification.team", "notify.", "publish.status.completed")
            ):
                await runtime.source.emit(event_payload(f"ignored-{index}", event_type=event_type))
            return runtime.notifications.snapshot()
        finally:
            await runtime.stop()

    notifications = run(scenario())

    assert [item.event_id for item in notifications] == ["notify-1", "publish-1"]
    assert notifications[0].model_dump(by_alias=True, mode="json") == {
        "eventId": "notify-1",
        "eventType": "notify.team",
        "correlationId": "correlation-1",
        "timestamp": "2026-12-09T12:00:00Z",
        "source": "module2",
    }


def test_rabbitmq_notification_is_idempotent_after_ack_failure(caplog, monkeypatch):
    monkeypatch.setattr(get_logger(), "propagate", True)
    caplog.set_level(logging.ERROR, logger=get_logger().name)
    config = Settings(EVENTS_SOURCE="rabbitmq", RABBITMQ_URL="amqp://secret@broker/vhost")
    runtime = build_event_runtime(config)
    payload = event_payload(
        "sensitive-id", event_type="publish.failed", correlation_id="sensitive-correlation"
    )
    payload["payload"] = {"details": "sensitive-payload"}
    body = json.dumps(payload).encode()
    first = AsyncMock(body=body)
    first.ack.side_effect = RuntimeError("sensitive-exception")
    redelivery = AsyncMock(body=body)

    async def scenario():
        await runtime.source._on_message(first)
        await runtime.source._on_message(redelivery)

    run(scenario())

    assert {"notify.*", "publish.*"} <= set(config.rabbitmq_routing_key_list)
    first.reject.assert_awaited_once_with(requeue=True)
    redelivery.ack.assert_awaited_once()
    redelivery.reject.assert_not_awaited()
    assert [item.event_id for item in runtime.notifications.snapshot()] == ["sensitive-id"]
    [record] = caplog.records
    assert record.errorCode == "EVENT_DELIVERY_ERROR"
    assert record.exc_info is None
    assert "sensitive-" not in str(vars(record))


def test_sse_serialization_contains_contract_fields():
    event = EventEnvelope.model_validate(event_payload("event-1"))

    frame = format_sse_event(event)

    assert frame.startswith("id: event-1\nevent: video.uploaded\ndata: ")
    assert frame.endswith("\n\n")
    assert json.loads(frame.split("data: ", 1)[1])[
        "correlationId"
    ] == "correlation-1"


def test_sse_route_delivers_new_event_and_cleans_subscription():
    async def scenario():
        hub = EventHub()
        runtime = EventRuntime(hub=hub, source=MockEventSource(hub))
        response = await stream_events(
            request_for_stream(),
            runtime=runtime,
            correlation_id=None,
            last_event_id=None,
        )
        iterator = response.body_iterator.__aiter__()
        retry = await iterator.__anext__()
        await hub.publish(event_payload("event-1"))
        event_frame = await iterator.__anext__()
        await iterator.aclose()
        return retry, event_frame, hub.active_subscriptions

    retry, event_frame, active_subscriptions = run(scenario())

    assert retry.startswith("retry: ")
    assert "id: event-1" in event_frame
    assert '"type":"video.uploaded"' in event_frame
    assert active_subscriptions == 0


def test_sse_route_replays_after_last_event_id_and_filters_correlation():
    async def scenario():
        hub = EventHub()
        await hub.publish(event_payload("event-1", correlation_id="target"))
        await hub.publish(event_payload("event-2", correlation_id="other"))
        await hub.publish(event_payload("event-3", correlation_id="target"))
        runtime = EventRuntime(hub=hub, source=MockEventSource(hub))
        response = await stream_events(
            request_for_stream(),
            runtime=runtime,
            correlation_id="target",
            last_event_id="event-1",
        )
        iterator = response.body_iterator.__aiter__()
        await iterator.__anext__()
        event_frame = await iterator.__anext__()
        await iterator.aclose()
        return event_frame

    frame = run(scenario())

    assert "id: event-3" in frame
    assert "event-2" not in frame


def test_sse_route_requires_jwt():
    original_secret = settings.jwt_secret
    original_algorithm = settings.jwt_algorithm
    settings.jwt_secret = JWT_SECRET
    settings.jwt_algorithm = "HS256"
    try:
        with TestClient(app) as client:
            response = client.get("/api/events/stream")
    finally:
        settings.jwt_secret = original_secret
        settings.jwt_algorithm = original_algorithm

    assert response.status_code == 401
