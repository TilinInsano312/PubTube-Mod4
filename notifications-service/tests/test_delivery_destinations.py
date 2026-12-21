import asyncio
from uuid import uuid4

from notifications_app.delivery_destinations import ConfiguredDestinations
from notifications_app.webhook import WebhookConfig

DISCORD = "https://discord.com/api/webhooks/1/test-token"


def config():
    return WebhookConfig.from_env({"WEBHOOK_ENABLED": "true", "DISCORD_WEBHOOK_URL": DISCORD})


def test_team_channel_covers_every_owner_without_email():
    destinations = ConfiguredDestinations({"*": {"webhooks": ["discord"], "email": "all@example.test"}}, config())
    owner = uuid4()
    hook = asyncio.run(destinations.resolve(owner, "discord"))
    assert hook is not None and hook.url == DISCORD and hook.owner_id == owner
    recipient = asyncio.run(destinations.resolve(owner))
    assert recipient.email == ""
    assert asyncio.run(destinations.resolve(owner, "slack")) is None


def test_explicit_owner_settings_still_win():
    owner = uuid4()
    destinations = ConfiguredDestinations(
        {"*": {"webhooks": ["discord"]}, str(owner): {"email": "owner@example.test", "webhooks": []}}, config(),
    )
    assert asyncio.run(destinations.resolve(owner)).email == "owner@example.test"
    assert asyncio.run(destinations.resolve(owner, "discord")) is None


def test_without_team_key_unknown_owner_is_rejected():
    destinations = ConfiguredDestinations({}, config())
    assert asyncio.run(destinations.resolve(uuid4(), "discord")) is None
