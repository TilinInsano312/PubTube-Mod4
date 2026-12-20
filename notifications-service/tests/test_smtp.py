"""Focused SMTP adapter tests using an in-process smtplib double."""

from __future__ import annotations

import asyncio
import logging
import smtplib
import threading
from uuid import uuid4

import pytest

from notifications_app.delivery import (
    DeliveryErrorClass,
    DeliveryStatus,
    NotificationDelivery,
    NotificationMessage,
    EmailAttachment,
)
from notifications_app.recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient, StaticRecipientResolver
from notifications_app.smtp import SMTPConfig, SMTPConfigurationError, SMTPProvider


VALID_ENV = {
    "SMTP_ENABLED": "true",
    "SMTP_HOST": "mail.example.test",
    "SMTP_PORT": "587",
    "SMTP_USERNAME": "smtp-user",
    "SMTP_PASSWORD": "smtp-password-that-must-not-be-logged",
    "SMTP_FROM_EMAIL": "no-reply@example.test",
    "SMTP_FROM_NAME": "PubTube",
    "SMTP_USE_TLS": "false",
    "SMTP_USE_SSL": "false",
    "SMTP_TIMEOUT_SECONDS": "3.5",
}


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    send_error: Exception | None = None
    login_error: Exception | None = None
    init_error: Exception | None = None

    def __init__(self, host, port, *, timeout, context=None):
        if self.__class__.init_error:
            raise self.__class__.init_error
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.started_tls = False
        self.logged_in = None
        self.message = None
        self.thread_id = threading.get_ident()
        self.__class__.instances.append(self)

    def starttls(self, *, context):
        self.started_tls = True
        self.tls_context = context

    def login(self, username, password):
        if self.__class__.login_error:
            raise self.__class__.login_error
        self.logged_in = (username, password)

    def send_message(self, message):
        if self.__class__.send_error:
            raise self.__class__.send_error
        self.message = message

    def quit(self):
        return (221, b"bye")

    def close(self):
        return None


def setup_function():
    FakeSMTP.instances = []
    FakeSMTP.send_error = None
    FakeSMTP.login_error = None
    FakeSMTP.init_error = None


def recipient(email: str = "alice@example.test") -> AuthorizedRecipient:
    return AuthorizedRecipient(uuid4(), email, "authorized-test-resolver")


def message(**overrides) -> NotificationMessage:
    values = {
        "recipient": recipient(),
        "subject": "Publication completed",
        "text_body": "The publication is ready.",
        "correlation_id": "corr-smtp-test",
    }
    values.update(overrides)
    return NotificationMessage(**values)


def provider(**overrides) -> SMTPProvider:
    env = {**VALID_ENV, **overrides.pop("env", {})}
    config = SMTPConfig.from_env(env)
    return SMTPProvider(config, smtp_factory=FakeSMTP, smtp_ssl_factory=FakeSMTP, **overrides)


def run(coroutine):
    return asyncio.run(coroutine)


def test_successful_delivery_runs_smtp_off_the_event_loop_and_preserves_correlation_id():
    main_thread = threading.get_ident()
    result = run(provider().deliver(message()))

    assert result.status is DeliveryStatus.SENT
    assert result.succeeded and not result.retryable
    assert result.correlation_id == "corr-smtp-test"
    assert FakeSMTP.instances[0].thread_id != main_thread
    assert FakeSMTP.instances[0].logged_in == (
        "smtp-user",
        "smtp-password-that-must-not-be-logged",
    )


def test_smtp_disabled_by_default_does_not_open_a_connection():
    smtp = SMTPProvider.from_environment({}, smtp_factory=FakeSMTP, smtp_ssl_factory=FakeSMTP)

    result = run(smtp.deliver(message()))

    assert not smtp.enabled
    assert result.status is DeliveryStatus.DISABLED
    assert result.error_code == "smtp_disabled"
    assert not FakeSMTP.instances


def test_invalid_enabled_configuration_disables_provider_without_breaking_startup():
    smtp = SMTPProvider.from_environment(
        {"SMTP_ENABLED": "true", "SMTP_FROM_EMAIL": "not-an-email"},
        smtp_factory=FakeSMTP,
        smtp_ssl_factory=FakeSMTP,
    )

    result = run(smtp.deliver(message()))

    assert not smtp.enabled
    assert result.status is DeliveryStatus.FAILED
    assert result.error_class is DeliveryErrorClass.CONFIGURATION
    assert result.error_code == "smtp_configuration_invalid"
    assert not FakeSMTP.instances


def test_configuration_rejects_conflicting_tls_modes_and_incomplete_credentials():
    with pytest.raises(SMTPConfigurationError):
        SMTPConfig.from_env({**VALID_ENV, "SMTP_USE_TLS": "true", "SMTP_USE_SSL": "true"})
    with pytest.raises(SMTPConfigurationError):
        SMTPConfig.from_env({**VALID_ENV, "SMTP_PASSWORD": ""})


def test_starttls_and_implicit_ssl_are_selected_by_configuration():
    tls_result = run(provider(env={**VALID_ENV, "SMTP_USE_TLS": "true"}).deliver(message()))
    assert tls_result.succeeded
    assert FakeSMTP.instances[-1].started_tls

    ssl_result = run(
        provider(
            env={**VALID_ENV, "SMTP_USE_TLS": "false", "SMTP_USE_SSL": "true", "SMTP_PORT": "465"}
        ).deliver(message())
    )
    assert ssl_result.succeeded
    assert FakeSMTP.instances[-1].context is not None


def test_wrong_credentials_are_permanent_authentication_failures(caplog):
    FakeSMTP.login_error = smtplib.SMTPAuthenticationError(535, b"authentication failed")
    smtp = provider()

    with caplog.at_level(logging.WARNING):
        result = run(smtp.deliver(message()))

    assert result.status is DeliveryStatus.FAILED
    assert result.error_class is DeliveryErrorClass.AUTHENTICATION
    assert result.error_code == "smtp_authentication_failed"
    assert not result.retryable
    assert result.smtp_code == 535
    assert "smtp-password-that-must-not-be-logged" not in caplog.text
    assert "alice@example.test" not in caplog.text
    assert "Publication completed" not in caplog.text


@pytest.mark.parametrize(
    ("exception", "expected_class", "retryable"),
    [
        (TimeoutError(), DeliveryErrorClass.TRANSIENT, True),
        (smtplib.SMTPResponseException(421, b"try later"), DeliveryErrorClass.TRANSIENT, True),
        (smtplib.SMTPResponseException(550, b"rejected"), DeliveryErrorClass.PERMANENT, False),
        (smtplib.SMTPRecipientsRefused({"alice@example.test": (450, b"try later")}), DeliveryErrorClass.TRANSIENT, True),
        (smtplib.SMTPRecipientsRefused({"alice@example.test": (550, b"rejected")}), DeliveryErrorClass.PERMANENT, False),
    ],
)
def test_smtp_errors_are_classified_for_the_retry_policy(exception, expected_class, retryable):
    FakeSMTP.send_error = exception

    result = run(provider().deliver(message()))

    assert result.status is DeliveryStatus.FAILED
    assert result.error_class is expected_class
    assert result.retryable is retryable


def test_connection_timeout_is_transient_and_never_retried_inside_adapter():
    FakeSMTP.init_error = ConnectionRefusedError("connection refused")

    result = run(provider().deliver(message()))

    assert result.error_class is DeliveryErrorClass.TRANSIENT
    assert result.retryable
    assert len(FakeSMTP.instances) == 0


def test_invalid_recipient_is_rejected_before_connecting():
    result = run(provider().deliver(message(recipient=recipient("invalid-address"))))

    assert result.status is DeliveryStatus.REJECTED
    assert result.error_class is DeliveryErrorClass.INVALID_RECIPIENT
    assert not FakeSMTP.instances


def test_unresolved_recipient_cannot_be_sent_even_if_it_looks_like_an_email():
    result = run(
        provider().send(
            recipient="alice@example.test",
            subject="Should be rejected",
            text_body="No arbitrary email fallback.",
        )
    )

    assert result.status is DeliveryStatus.REJECTED
    assert result.error_class is DeliveryErrorClass.UNAUTHORIZED
    assert not FakeSMTP.instances


def test_email_delivery_requires_email_specific_authorization():
    result = run(
        provider().deliver(
            message(recipient=AuthorizedDeliveryIdentity(uuid4(), "authorized-owner-source"))
        )
    )

    assert result.status is DeliveryStatus.REJECTED
    assert result.error_class is DeliveryErrorClass.UNAUTHORIZED
    assert result.error_code == "email_recipient_not_authorized"
    assert not FakeSMTP.instances


def test_message_generation_supports_text_html_and_pdf_attachment():
    result = run(
        provider().deliver(
            message(
                html_body="<p>The <strong>publication</strong> is ready.</p>",
                attachments=(EmailAttachment("report.pdf", b"%PDF-test", "application/pdf"),),
            )
        )
    )

    sent = FakeSMTP.instances[0].message
    assert result.succeeded
    assert sent["To"] == "alice@example.test"
    assert sent["From"] == "PubTube <no-reply@example.test>"
    assert sent["Subject"] == "Publication completed"
    assert sent.get_body(preferencelist=("plain",)).get_content().strip() == "The publication is ready."
    assert sent.get_body(preferencelist=("html",)).get_content().strip() == "<p>The <strong>publication</strong> is ready.</p>"
    pdf_parts = [part for part in sent.iter_attachments() if part.get_filename() == "report.pdf"]
    assert len(pdf_parts) == 1
    assert pdf_parts[0].get_content_type() == "application/pdf"
    assert pdf_parts[0].get_payload(decode=True) == b"%PDF-test"


def test_delivery_interface_and_recipient_resolver_double_are_reusable():
    user_id = uuid4()
    resolver = StaticRecipientResolver({user_id: "owner@example.test"})
    resolved = run(resolver.resolve(user_id, correlation_id="corr-resolver"))

    smtp = provider()
    assert isinstance(smtp, NotificationDelivery)
    assert resolved is not None
    assert resolved.user_id == user_id
    assert resolved.email == "owner@example.test"
    assert run(resolver.resolve(uuid4())) is None
