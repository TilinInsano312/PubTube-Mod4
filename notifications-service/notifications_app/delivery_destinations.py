"""Operator-controlled owner allowlist for external notifications.

Keys are user UUIDs. The special key ``"*"`` is a team channel: every owner
without an explicit entry gets the webhooks it lists (e.g. a shared Discord
server). ``"*"`` never grants email, because one address cannot belong to
every owner.
"""

from uuid import UUID

from .recipients import AuthorizedRecipient
from .webhook import AuthorizedWebhookDestination, WebhookConfig

TEAM_KEY = "*"


class ConfiguredDestinations:
    def __init__(self, owners: dict, webhooks: WebhookConfig):
        owners = dict(owners)
        team = owners.pop(TEAM_KEY, None) or {}
        self.team_webhooks = tuple(team.get("webhooks", []))
        self.owners = {UUID(owner): settings for owner, settings in owners.items()}
        self.webhooks = webhooks

    async def resolve(self, user_id: UUID, platform: str | None = None, *, correlation_id=None):
        settings = self.owners.get(user_id)
        if not settings:
            if not self.team_webhooks:
                return None
            settings = {"webhooks": list(self.team_webhooks)}
            source = "operator-team"
        else:
            source = "operator"
        if platform is None:
            return AuthorizedRecipient(user_id, settings.get("email", ""), source)
        url = getattr(self.webhooks, f"{platform}_url")
        if platform in settings.get("webhooks", []) and url:
            return AuthorizedWebhookDestination(user_id, platform, url, source)
        return None
