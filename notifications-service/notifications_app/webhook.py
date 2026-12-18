"""One-shot Slack and Discord delivery adapters; routing and retries belong to the worker."""
from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from .delivery import (
    DeliveryErrorClass,
    DeliveryResult,
    DeliveryStatus,
    NotificationDelivery,
    NotificationMessage,
)

log = logging.getLogger(__name__)
_HOSTS = {"discord": {"discord.com", "discordapp.com"}, "slack": {"hooks.slack.com"}}


class WebhookConfigurationError(ValueError):
    def __init__(self, field: str):
        super().__init__(f"invalid webhook configuration field {field}")


def validate_url(url: str, platform: str) -> None:
    """Accept only official HTTPS incoming webhook endpoints, without URL credentials."""
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == "https" and parsed.hostname in _HOSTS[platform]
                 and parsed.port in (None, 443) and not parsed.username and not parsed.password
                 and not parsed.fragment and not parsed.query and not any(c.isspace() for c in url))
        if platform == "discord":
            valid = valid and parsed.path.startswith("/api/webhooks/") and len(parsed.path.split("/")) >= 5
        else:
            valid = valid and parsed.path.startswith("/services/") and len(parsed.path.split("/")) >= 5
    except (ValueError, KeyError):
        valid = False
    if not valid:
        raise WebhookConfigurationError("URL")


@dataclass(frozen=True)
class AuthorizedWebhookDestination:
    owner_id: UUID
    platform: str
    url: str
    source: str

    def __post_init__(self):
        validate_url(self.url, self.platform)
        if not self.source:
            raise WebhookConfigurationError("destination source")


class WebhookDestinationResolver(Protocol):
    async def resolve(self, owner_id: UUID, platform: str, *, correlation_id: str | None = None) -> AuthorizedWebhookDestination | None: ...


class StaticWebhookDestinationResolver:
    """Test fixture; production must use a trusted owner-scoped authorization source."""
    def __init__(self, destinations: Mapping[tuple[UUID, str], str]):
        self._destinations = dict(destinations)

    async def resolve(self, owner_id: UUID, platform: str, *, correlation_id: str | None = None):
        url = self._destinations.get((owner_id, platform))
        return AuthorizedWebhookDestination(owner_id, platform, url, "fixture") if url else None


@dataclass(frozen=True)
class WebhookConfig:
    enabled: bool = False
    discord_url: str = ""
    slack_url: str = ""
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None):
        env = os.environ if environ is None else environ
        flag = env.get("WEBHOOK_ENABLED", "false").lower()
        if flag not in ("true", "false"):
            raise WebhookConfigurationError("WEBHOOK_ENABLED")
        try:
            timeout = float(env.get("WEBHOOK_TIMEOUT_SECONDS", "10"))
        except ValueError as exc:
            raise WebhookConfigurationError("WEBHOOK_TIMEOUT_SECONDS") from exc
        if not math.isfinite(timeout) or timeout <= 0:
            raise WebhookConfigurationError("WEBHOOK_TIMEOUT_SECONDS")
        urls = {p: env.get(f"{p.upper()}_WEBHOOK_URL", "") for p in _HOSTS}
        for platform, url in urls.items():
            if url:
                validate_url(url, platform)
        return cls(flag == "true", urls["discord"], urls["slack"], timeout)


class WebhookProvider(NotificationDelivery):
    def __init__(self, platform: str, config: WebhookConfig, resolver: WebhookDestinationResolver | None = None,
                 client: httpx.AsyncClient | None = None):
        if platform not in _HOSTS:
            raise ValueError("unsupported webhook platform")
        self.platform, self.config, self.resolver, self.client = platform, config, resolver, client

    async def deliver(self, message: NotificationMessage) -> DeliveryResult:
        cid = message.correlation_id
        def result(status, error=None, code=None, retry_after=None):
            log.info("webhook delivery", extra={"correlationId": cid, "provider": self.platform,
                                                "deliveryStatus": status.value, "error_code": code})
            return DeliveryResult(status=status, correlation_id=cid, error_class=error, error_code=code, retry_after_seconds=retry_after)

        if not self.config.enabled or not getattr(self.config, f"{self.platform}_url"):
            return result(DeliveryStatus.DISABLED)
        if self.resolver is None:
            return result(DeliveryStatus.REJECTED, DeliveryErrorClass.UNAUTHORIZED, "NO_AUTHORIZED_DESTINATION")
        try:
            destination = await self.resolver.resolve(message.recipient.user_id, self.platform, correlation_id=cid)
            if destination is None or destination.owner_id != message.recipient.user_id or destination.platform != self.platform:
                return result(DeliveryStatus.REJECTED, DeliveryErrorClass.UNAUTHORIZED, "NO_AUTHORIZED_DESTINATION")
            validate_url(destination.url, self.platform)
            # Only the configured endpoint may be used. The resolver grants ownership,
            # while the environment grants the exact external destination.
            if destination.url != getattr(self.config, f"{self.platform}_url"):
                return result(DeliveryStatus.REJECTED, DeliveryErrorClass.UNAUTHORIZED, "DESTINATION_NOT_CONFIGURED")
        except (WebhookConfigurationError, ValueError, TypeError):
            return result(DeliveryStatus.REJECTED, DeliveryErrorClass.UNAUTHORIZED, "INVALID_DESTINATION")

        content = f"{message.subject}\n{message.text_body or message.html_body or ''}"
        # Discord suppresses all parsed mentions. Slack escapes its control syntax.
        if self.platform == "discord":
            payload = {"content": content, "allowed_mentions": {"parse": []}}
        else:
            escaped = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
            payload = {"text": escaped, "link_names": False}
        try:
            if self.client is None:
                async with httpx.AsyncClient(timeout=self.config.timeout_seconds, follow_redirects=False, trust_env=False) as client:
                    response = await client.post(destination.url, json=payload)
            else:
                response = await self.client.post(destination.url, json=payload, timeout=self.config.timeout_seconds, follow_redirects=False)
        except (httpx.TimeoutException, httpx.TransportError):
            return result(DeliveryStatus.FAILED, DeliveryErrorClass.TRANSIENT, "TRANSPORT_ERROR")
        status = response.status_code
        if status in (200, 204):
            return result(DeliveryStatus.SENT)
        if status == 429:
            # Retry-After is intentionally left to the worker's future retry policy.
            try:
                retry_after = float(response.headers.get("Retry-After", ""))
                if not math.isfinite(retry_after) or retry_after < 0:
                    retry_after = None
            except ValueError:
                retry_after = None
            return result(DeliveryStatus.FAILED, DeliveryErrorClass.TRANSIENT, "RATE_LIMITED", retry_after)
        if status >= 500:
            return result(DeliveryStatus.FAILED, DeliveryErrorClass.TRANSIENT, "HTTP_5XX")
        if status in (401, 403):
            return result(DeliveryStatus.FAILED, DeliveryErrorClass.AUTHENTICATION, "HTTP_AUTH")
        if 300 <= status < 400:
            return result(DeliveryStatus.FAILED, DeliveryErrorClass.PERMANENT, "REDIRECT_BLOCKED")
        return result(DeliveryStatus.FAILED, DeliveryErrorClass.PERMANENT, f"HTTP_{status}")
