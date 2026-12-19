"""Operator-controlled owner allowlist for external notifications."""

from uuid import UUID

from .recipients import AuthorizedRecipient
from .webhook import AuthorizedWebhookDestination, WebhookConfig


class ConfiguredDestinations:
    def __init__(self, owners: dict, webhooks: WebhookConfig):
        self.owners = {UUID(owner): settings for owner, settings in owners.items()}
        self.webhooks = webhooks

    async def resolve(self, user_id: UUID, platform: str | None = None, *, correlation_id=None):
        settings = self.owners.get(user_id)
        if not settings:
            return None
        if platform is None:
            return AuthorizedRecipient(user_id, settings.get("email", ""), "operator")
        url = getattr(self.webhooks, f"{platform}_url")
        if platform in settings.get("webhooks", []) and url:
            return AuthorizedWebhookDestination(user_id, platform, url, "operator")
        return None
