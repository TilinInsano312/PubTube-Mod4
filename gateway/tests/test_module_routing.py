import asyncio
import gzip
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_upstream_service
from app.core.config import settings
from app.events.access import ContractOwnerEventAccessPolicy
from app.main import app
from app.services.upstreams import UpstreamService


JWT_SECRET = "test-only-routing-secret-123456789"
JWT_ALGORITHM = "HS256"
TIMEOUT = httpx.Timeout(connect=1, read=2, write=3, pool=4)


def create_token() -> str:
    """Create a short-lived token for protected routing tests."""

    payload = {
        "sub": "routing-user", "kind": "user", "role": "user",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


@pytest.mark.parametrize("action", ["register", "login", "refresh", "logout"])
def test_user_auth_proxy_preserves_payload_and_session_headers(routing_client, action):
    client, observed = routing_client
    headers = {
        "Cookie": "pubtube_refresh=browser-session",
        "Origin": "https://frontend.example",
        "X-CSRF-Protection": "1",
        "X-Correlation-Id": "auth-correlation",
        "Content-Type": "application/json",
    }
    response = client.post(f"/api/auth/{action}?failure=cookies", headers=headers, content=b'{"email":"test@example.com"}')
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert len(response.headers.get_list("set-cookie")) == 2
    upstream = observed[-1]
    assert upstream.url.path == f"/api/auth/{action}"
    assert upstream.content == b'{"email":"test@example.com"}'
    for name in ("Cookie", "Origin", "X-CSRF-Protection", "X-Correlation-Id"):
        assert upstream.headers[name] == headers[name]


def test_me_requires_jwt_and_forwards_authorization(routing_client):
    client, observed = routing_client
    assert client.get("/api/auth/me").status_code == 401
    authorization = f"Bearer {create_token()}"
    response = client.get("/api/auth/me", headers={"Authorization": authorization})
    assert response.status_code == 200
    assert observed[-1].headers["Authorization"] == authorization


@pytest.fixture
def routing_client(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, list[httpx.Request]]]:
    monkeypatch.setattr(settings, "jwt_secret", JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_algorithm", JWT_ALGORITHM)
    monkeypatch.setattr(settings, "module1_url", "http://module1.test")
    monkeypatch.setattr(settings, "module2_url", "http://module2.test")
    monkeypatch.setattr(settings, "module3_url", "http://module3.test")

    observed: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        await request.aread()
        observed.append(request)
        if request.url.params.get("failure") == "unauthorized":
            return httpx.Response(401, json={"detail": "catalog denied"}, request=request)
        if request.url.params.get("failure") == "connect":
            raise httpx.ConnectError("module unavailable", request=request)
        if request.url.params.get("failure") == "timeout":
            raise httpx.ReadTimeout("module timed out", request=request)
        if request.url.params.get("failure") == "validation":
            return httpx.Response(
                422,
                content=b'{"detail":"invalid content"}',
                headers={"X-Upstream-Error": "validation"},
                request=request,
            )
        if request.url.params.get("failure") == "status":
            return httpx.Response(
                503,
                content=b'{"detail":"module unavailable"}',
                headers={"X-Upstream-Error": "true"},
                request=request,
            )
        if request.url.path == "/api/auth/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "module3-issued-jwt",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                },
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
                request=request,
            )
        if request.url.params.get("response") == "compressed":
            return httpx.Response(
                200, content=gzip.compress(b'{"ok":true}'),
                headers={"Content-Encoding": "gzip", "Server": "upstream",
                         "Date": "Mon, 14 Dec 2026 12:00:00 GMT"},
            )
        if request.url.params.get("failure") == "cookies":
            return httpx.Response(
                200,
                content=b'{"accepted":true}',
                headers=[
                    ("Set-Cookie", "session=first; Path=/"),
                    ("Set-Cookie", "session=second; Path=/"),
                    ("X-Upstream", "repeated"),
                ],
                request=request,
            )
        return httpx.Response(
            201
            if request.url.path == "/api/content" and request.method == "POST"
            else 200,
            content=b'{"accepted":true}',
            headers={"Content-Type": "application/json", "X-Upstream": "stub"},
            request=request,
        )

    upstream_http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    upstream_service = UpstreamService(
        client=upstream_http_client,
        timeout=TIMEOUT,
        config=settings,
    )
    app.dependency_overrides[get_upstream_service] = lambda: upstream_service

    try:
        # The shared app retains rate-limit windows between tests.
        with TestClient(app, client=(f"routing-{uuid4()}", 50000)) as client:
            yield client, observed
    finally:
        app.dependency_overrides.pop(get_upstream_service, None)
        asyncio.run(upstream_http_client.aclose())


@pytest.mark.parametrize(
    ("method", "path", "expected_url"),
    [
        (
            "POST",
            "/api/content/content-123/listo",
            "http://module1.test/api/content/content-123/listo",
        ),
        (
            "POST",
            "/api/content/content-123/thumbnail",
            "http://module1.test/api/content/content-123/thumbnail",
        ),
        (
            "POST",
            "/api/content?draft=true",
            "http://module1.test/api/content?draft=true",
        ),
        (
            "PUT",
            "/api/content/content-123/metadata?lang=es",
            "http://module1.test/api/content/content-123/metadata?lang=es",
        ),
        (
            "GET",
            "/api/content/videos/nested?tag=a&tag=b",
            "http://module1.test/api/content/videos/nested?tag=a&tag=b",
        ),
        (
            "POST",
            "/api/publish/schedule",
            "http://module3.test/api/publish/schedule",
        ),
        (
            "POST",
            "/api/publish/publication-123/now",
            "http://module3.test/api/publish/publication-123/now",
        ),
        (
            "GET",
            "/api/publish/publication-123/status",
            "http://module3.test/api/publish/publication-123/status",
        ),
        (
            "GET",
            "/api/publish?state=failed&limit=20",
            "http://module3.test/api/publish?state=failed&limit=20",
        ),
    ],
)
def test_module_routes_preserve_method_path_and_query(
    routing_client: tuple[TestClient, list[httpx.Request]],
    method: str,
    path: str,
    expected_url: str,
) -> None:
    client, observed = routing_client

    authorization = f"Bearer {create_token()}"
    response = client.request(
        method,
        path,
        headers={
            "Authorization": authorization,
            "X-Correlation-Id": "route-correlation-id",
        },
        content=b'{"contentId":"content-123"}' if method != "GET" else None,
    )

    assert response.status_code in {200, 201}
    assert response.json() == {"accepted": True}
    assert response.headers["X-Upstream"] == "stub"
    assert len(observed) == 1
    assert observed[0].method == method
    assert str(observed[0].url) == expected_url
    assert observed[0].headers["Authorization"] == authorization
    assert observed[0].headers["X-Correlation-Id"] == "route-correlation-id"


def test_content_upload_requires_valid_session_before_forwarding(routing_client, monkeypatch):
    client, observed = routing_client
    monkeypatch.setattr(settings, "public_test_routes", False)
    response = client.post(
        "/api/content/init",
        headers={"Authorization": "Bearer invalid", "X-User-Id": str(uuid4())},
        json={"filename": "test.mp4"},
    )
    assert response.status_code == 401
    assert observed == []


def test_module_route_preserves_request_body(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client
    body = b'{"title":"Nuevo titulo"}'

    response = client.put(
        "/api/content/content-123/metadata",
        content=body,
        headers={
            "Authorization": f"Bearer {create_token()}",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 200
    assert observed[0].content == body
    assert observed[0].headers["Content-Type"] == "application/json"


def test_module1_multipart_body_and_headers_are_forwarded(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.post(
        "/api/content",
        data={"title": "Video de prueba"},
        files={
            "file": ("video.mp4", b"video-content", "video/mp4"),
            "thumbnail": ("thumbnail.jpg", b"thumbnail-content", "image/jpeg"),
        },
        headers={
            "Authorization": f"Bearer {create_token()}",
            "X-Correlation-Id": "multipart-correlation-id",
        },
    )

    assert response.status_code == 201
    forwarded = observed[0]
    assert forwarded.url.path == "/api/content"
    assert forwarded.headers["Content-Type"].startswith("multipart/form-data;")
    assert b'name="file"' in forwarded.content
    assert b"video-content" in forwarded.content
    assert b'name="thumbnail"' in forwarded.content
    assert b"thumbnail-content" in forwarded.content
    assert forwarded.headers["X-Correlation-Id"] == "multipart-correlation-id"


def test_upstream_status_body_and_headers_are_propagated(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.get(
        "/api/events/health?failure=status",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 503
    assert response.content == b'{"detail":"module unavailable"}'
    assert response.headers["X-Upstream-Error"] == "true"
    assert len(observed) == 1


def test_repeated_upstream_headers_are_preserved(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, _ = routing_client

    response = client.get(
        "/api/events/health?failure=cookies",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 200
    assert response.headers.get_list("set-cookie") == [
        "session=first; Path=/",
        "session=second; Path=/",
    ]
    assert response.headers.get_list("content-length") == [str(len(response.content))]


def test_unavailable_upstream_returns_gateway_error(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, _ = routing_client

    response = client.get(
        "/api/events/health?failure=connect",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "Upstream module unavailable: module2",
        "code": "UPSTREAM_UNAVAILABLE",
        "module": "module2",
    }


def test_module1_unavailable_upstream_returns_gateway_error(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, _ = routing_client

    response = client.get(
        "/api/content?failure=connect",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "Upstream module unavailable: module1",
        "code": "UPSTREAM_UNAVAILABLE",
        "module": "module1",
    }


def test_module1_timeout_returns_gateway_error(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, _ = routing_client

    response = client.get(
        "/api/content?failure=timeout",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 504
    assert response.json() == {
        "detail": "Upstream module timed out: module1",
        "code": "UPSTREAM_TIMEOUT",
        "module": "module1",
    }


def test_module1_client_error_is_preserved(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, _ = routing_client

    response = client.get(
        "/api/content?failure=validation",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    assert response.status_code == 422
    assert response.content == b'{"detail":"invalid content"}'
    assert response.headers["X-Upstream-Error"] == "validation"


def test_module1_generates_and_propagates_correlation_id(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.get(
        "/api/content",
        headers={"Authorization": f"Bearer {create_token()}"},
    )

    correlation_id = response.headers["X-Correlation-Id"]
    UUID(correlation_id)
    assert observed[0].headers["X-Correlation-Id"] == correlation_id


def test_module_route_requires_jwt_before_calling_upstream(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.get("/api/events/correlation-123")

    assert response.status_code == 401
    assert observed == []


def test_module3_token_endpoint_is_public_and_forwards_client_credentials(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.post(
        "/api/auth/token",
        data={"grant_type": "client_credentials"},
        auth=("service-client", "private-client-secret"),
    )

    assert response.status_code == 200
    assert response.json()["access_token"] == "module3-issued-jwt"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"
    assert len(observed) == 1
    assert str(observed[0].url) == "http://module3.test/api/auth/token"
    assert observed[0].headers["Authorization"].startswith("Basic ")
    assert observed[0].content == b"grant_type=client_credentials"


def test_health_route_remains_a_local_module4_route(
    routing_client: tuple[TestClient, list[httpx.Request]],
) -> None:
    client, observed = routing_client

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "gateway"}
    assert observed == []


def test_event_history_fails_closed_without_ownership_contract(routing_client):
    client, observed = routing_client
    user_token = jwt.encode(
        {"sub": "user-a", "kind": "user", "role": "user", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    response = client.get("/api/events/00112233-4455-4677-8899-aabbccddeeff", headers={"Authorization": f"Bearer {user_token}"})
    assert response.status_code == 503
    assert observed == []



def test_event_history_filters_each_row_and_hides_private_trace(routing_client, monkeypatch):
    client, observed = routing_client
    monkeypatch.setattr(
        app.state.event_runtime.hub, "policy",
        ContractOwnerEventAccessPolicy({"module-3"}, enabled=True),
    )
    correlation = "00112233-4455-4677-8899-aabbccddeeff"
    missing = "00112233-4455-4677-8899-aabbccddee00"
    broken = "00112233-4455-4677-8899-aabbccddee01"
    malformed = "00112233-4455-4677-8899-aabbccddee02"

    def auth(subject, kind="user"):
        token = jwt.encode(
            {"sub": subject, "kind": kind, "role": "user", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
            JWT_SECRET,
            algorithm=JWT_ALGORITHM,
        )
        return {"Authorization": f"Bearer {token}"}

    def row(event_id, owner, source="module-3", day=2):
        return {
            "id": event_id, "type": "publish.scheduled", "version": 1,
            "timestamp": f"2026-12-{day:02}T00:00:00Z", "source": source,
            "correlation_id": correlation, "causation_id": None,
            "routing_key": "m3.publish.scheduled", "payload": {"ownerId": owner},
        }

    async def handle(request):
        observed.append(request)
        reference = request.url.path.rsplit("/", 1)[1]
        if reference == missing:
            return httpx.Response(404, json={"detail": "M2 internal detail"})
        if reference == broken:
            raise httpx.ConnectError("M2 unavailable", request=request)
        if reference == malformed:
            return httpx.Response(200, json={"correlationId": correlation, "events": []})
        return httpx.Response(200, json={"correlationId": correlation, "events": [
            row("later", "alice"), row("hidden", "carol"), row("legacy", None),
            row("untrusted", "alice", source="unverified"), row("earlier", "alice", day=1),
        ]})

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    service = UpstreamService(client=upstream_client, timeout=TIMEOUT, config=settings)
    original_upstream = app.dependency_overrides[get_upstream_service]
    app.dependency_overrides[get_upstream_service] = lambda: service
    try:
        response = client.get(f"/api/events/{correlation}", headers=auth("alice"))
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        result = response.json()
        assert result["correlationId"] == correlation
        assert [event["id"] for event in result["events"]] == ["earlier", "later"]
        assert all(event["correlationId"] == correlation for event in result["events"])
        assert all("routing_key" not in event for event in result["events"])
        assert "authorization" not in observed[-1].headers
        private_response = client.get(f"/api/events/{correlation}", headers=auth("bob"))
        missing_response = client.get(f"/api/events/{missing}", headers=auth("bob"))
        assert private_response.status_code == missing_response.status_code == 404
        assert private_response.json() == missing_response.json()
        assert client.get(f"/api/events/{broken}", headers=auth("alice")).status_code == 503
        assert client.get(f"/api/events/{malformed}", headers=auth("alice")).status_code == 503
        assert client.get(f"/api/events/{correlation}", headers=auth("service", "service")).status_code == 403
    finally:
        app.dependency_overrides[get_upstream_service] = original_upstream
        asyncio.run(upstream_client.aclose())


def test_init_preserves_decoded_payload_without_stale_headers(routing_client):
    client, observed = routing_client
    response = client.post(
        "/api/content/init?response=compressed",
        headers={"Authorization": f"Bearer {create_token()}", "Accept-Encoding": "browser-only"},
        json={"filename": "test.mp4"},
    )
    assert observed[-1].url.path == "/api/content/init"
    assert "browser-only" not in observed[-1].headers.get("accept-encoding", "")
    assert response.json() == {"ok": True}
    assert not {"server", "date", "content-encoding"}.intersection(response.headers)


def test_init_requires_session_then_reports_transport_failure(routing_client, monkeypatch):
    from app.observability.logging import get_logger

    client, observed = routing_client
    monkeypatch.setattr(settings, "public_test_routes", False)
    assert client.post("/api/content/init").status_code == 401
    assert not observed
    records = []
    monkeypatch.setattr(get_logger(), "warning", lambda message, **kw: records.append(kw["extra"]))
    response = client.post(
        "/api/content/init?failure=connect",
        headers={"Authorization": f"Bearer {create_token()}"},
    )
    assert response.status_code == 502
    assert response.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert len(observed) == 1
    assert records == [{"upstreamService": "module1", "errorType": "ConnectError",
                        "errorCode": "UPSTREAM_UNAVAILABLE"}]


@pytest.mark.parametrize("path, source", [("/api/content", "module1"), ("/api/dashboard", "dashboard")])
def test_m3_user_session_and_error_origin(routing_client, monkeypatch, path, source):
    """Distinguish local rejection from a downstream 401 without changing the body."""
    client, observed = routing_client
    monkeypatch.setattr(settings, "dashboard_url", "http://dashboard.test")
    monkeypatch.setattr(settings, "jwt_issuer", "m3")
    monkeypatch.setattr(settings, "jwt_audience", "pubtube")
    monkeypatch.setattr(settings, "public_test_routes", False)
    claims = dict(sub="user-1", role="user", kind="user", iss="m3", aud="pubtube",
                  exp=datetime.now(timezone.utc) + timedelta(minutes=5))

    def bearer(**overrides):
        return "Bearer " + jwt.encode({**claims, **overrides}, JWT_SECRET, algorithm=JWT_ALGORITHM)

    for auth in ("", bearer(aud="other"), bearer(iss="other"), bearer(exp=1)):
        denied = client.get(path, headers={"Authorization": auth})
        assert denied.status_code == 401
        assert denied.headers["X-Error-Origin"] == "gateway"
    assert not observed
    headers = {"Authorization": bearer(), "X-Correlation-Id": "session-test"}
    accepted = client.get(path, headers=headers)
    assert accepted.status_code == 200
    assert accepted.headers["Cache-Control"] == "no-store"
    assert observed[-1].url.path == path
    for name, value in headers.items():
        assert observed[-1].headers[name] == value
    denied = client.get(path + "?failure=unauthorized", headers=headers)
    assert denied.status_code == 401
    assert denied.headers["X-Error-Origin"] == source
    assert denied.json() == {"detail": "catalog denied"}


def test_viewer_can_read_but_cannot_schedule(routing_client):
    client, observed = routing_client
    claims = {
        "sub": "viewer-test", "kind": "user", "role": "viewer",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    token = jwt.encode(claims, JWT_SECRET, algorithm=JWT_ALGORITHM)
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/publish/example/status", headers=headers).status_code == 200
    count = len(observed)
    denied = client.post("/api/publish/schedule", headers=headers, json={})
    assert denied.status_code == 403
    assert denied.json()["code"] == "INSUFFICIENT_PERMISSIONS"
    assert len(observed) == count
    service = jwt.encode({**claims, "kind": "service"}, JWT_SECRET, algorithm=JWT_ALGORITHM)
    assert client.get("/api/publish/health", headers={"Authorization": f"Bearer {service}"}).status_code == 200
