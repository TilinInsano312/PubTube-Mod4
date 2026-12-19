import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from notifications_app.delivery import (
    DeliveryErrorClass,
    DeliveryStatus,
    NotificationDelivery,
    NotificationMessage,
)
from notifications_app.recipients import AuthorizedRecipient
from notifications_app.recipients import AuthorizedDeliveryIdentity
from notifications_app.webhook import (
    StaticWebhookDestinationResolver,
    WebhookConfig,
    WebhookConfigurationError,
    WebhookProvider,
)

URLS = {"discord": "https://discord.com/api/webhooks/123/secret-token", "slack": "https://hooks.slack.com/services/A/B/C"}


def run(platform, response=204, *, enabled=True, resolver=True, transport=None):
    owner = uuid4()
    message = NotificationMessage(AuthorizedRecipient(owner, "owner@example.test", "fixture"),
                                  "publish.completed", "<@everyone> & <!channel>", correlation_id="corr-test")
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(response, headers={"Location": "http://127.0.0.1/private", "Retry-After": "2"})
    client = httpx.AsyncClient(transport=transport or httpx.MockTransport(handler))
    config = WebhookConfig(enabled, URLS["discord"] if platform == "discord" else "",
                           URLS["slack"] if platform == "slack" else "")
    destination = StaticWebhookDestinationResolver({(owner, platform): URLS[platform]}) if resolver else None
    provider = WebhookProvider(platform, config, destination, client)
    async def go():
        try:
            return await provider.deliver(message)
        finally:
            await client.aclose()
    return asyncio.run(go()), seen, provider


@pytest.mark.parametrize("platform,code", [("discord", 204), ("slack", 200)])
def test_success_payload_and_interface(platform, code):
    result, seen, provider = run(platform, code)
    assert isinstance(provider, NotificationDelivery)
    assert result.status is DeliveryStatus.SENT and result.correlation_id == "corr-test"
    payload = json.loads(seen[0].content)
    assert "publish.completed" in (payload.get("content") or payload.get("text"))
    if platform == "discord":
        assert payload["allowed_mentions"] == {"parse": []}
    else:
        assert "&lt;!channel&gt;" in payload["text"] and payload["link_names"] is False


def test_disabled_and_no_authorization():
    assert run("discord", enabled=False)[0].status is DeliveryStatus.DISABLED
    assert run("discord", resolver=False)[0].error_class is DeliveryErrorClass.UNAUTHORIZED


def test_webhook_delivery_needs_owner_identity_but_not_an_email_address():
    owner = uuid4()
    message = NotificationMessage(
        AuthorizedDeliveryIdentity(owner, "authorized-user-source"),
        "publish.completed",
        "Published",
        correlation_id="corr-no-email",
    )
    seen = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: (seen.append(request), httpx.Response(204))[1])
    )
    config = WebhookConfig(True, URLS["discord"], "")
    resolver = StaticWebhookDestinationResolver({(owner, "discord"): URLS["discord"]})
    provider = WebhookProvider("discord", config, resolver, client)

    async def go():
        try:
            return await provider.deliver(message)
        finally:
            await client.aclose()

    result = asyncio.run(go())

    assert result.status is DeliveryStatus.SENT
    assert len(seen) == 1


@pytest.mark.parametrize("url", ["http://discord.com/api/webhooks/1/2", "https://127.0.0.1/api/webhooks/1/2",
                                    "https://discord.com.evil.test/api/webhooks/1/2", "https://discord.com@evil.test/api/webhooks/1/2"])
def test_invalid_urls(url):
    with pytest.raises(WebhookConfigurationError):
        WebhookConfig.from_env({"DISCORD_WEBHOOK_URL": url})


@pytest.mark.parametrize("code,classification", [(400, DeliveryErrorClass.PERMANENT), (401, DeliveryErrorClass.AUTHENTICATION),
                                                     (403, DeliveryErrorClass.AUTHENTICATION), (404, DeliveryErrorClass.PERMANENT),
                                                     (429, DeliveryErrorClass.TRANSIENT), (500, DeliveryErrorClass.TRANSIENT),
                                                     (503, DeliveryErrorClass.TRANSIENT), (302, DeliveryErrorClass.PERMANENT)])
def test_http_failures(code, classification):
    result, seen, _ = run("discord", code)
    assert result.status is DeliveryStatus.FAILED and result.error_class is classification
    assert len(seen) == 1
    if code == 429:
        assert result.retry_after_seconds == 2


@pytest.mark.parametrize("error", [httpx.ConnectError("secret-token"), httpx.ReadTimeout("secret-token")])
def test_transport_failures(error):
    def fail(request):
        raise error
    result, _, _ = run("slack", transport=httpx.MockTransport(fail))
    assert result.retryable and result.error_code == "TRANSPORT_ERROR"


def test_logs_and_results_do_not_expose_secret(caplog):
    result, _, _ = run("discord", 429)
    assert "secret-token" not in str(result) + caplog.text
