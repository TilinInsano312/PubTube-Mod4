import pytest

from notifications_app.delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus
from notifications_app.retry import DeliveryRetryPolicy


def transient_result(**kwargs):
    return DeliveryResult(
        status=DeliveryStatus.FAILED,
        error_class=DeliveryErrorClass.TRANSIENT,
        **kwargs,
    )


def test_retries_transient_failures_with_capped_exponential_backoff():
    policy = DeliveryRetryPolicy(max_attempts=5, base_delay_seconds=1, max_delay_seconds=3)

    assert policy.decide(transient_result(), attempt=1).delay_seconds == 1
    assert policy.decide(transient_result(), attempt=2).delay_seconds == 2
    assert policy.decide(transient_result(), attempt=3).delay_seconds == 3
    assert policy.decide(transient_result(), attempt=4).delay_seconds == 3


def test_backoff_reaches_cap_for_very_small_base_delay():
    policy = DeliveryRetryPolicy(
        max_attempts=3001,
        base_delay_seconds=1e-300,
        max_delay_seconds=1e300,
    )

    assert policy.decide(transient_result(), attempt=3000).delay_seconds == 1e300


def test_stops_after_configured_attempt_limit():
    policy = DeliveryRetryPolicy(max_attempts=2)

    decision = policy.decide(transient_result(), attempt=2)

    assert not decision.should_retry
    assert decision.next_attempt is None
    assert decision.delay_seconds is None
    assert decision.reason == "attempts_exhausted"


@pytest.mark.parametrize(
    "result",
    [
        DeliveryResult(status=DeliveryStatus.SENT),
        DeliveryResult(status=DeliveryStatus.DISABLED),
        DeliveryResult(status=DeliveryStatus.FAILED, error_class=DeliveryErrorClass.PERMANENT),
        DeliveryResult(status=DeliveryStatus.REJECTED, error_class=DeliveryErrorClass.UNAUTHORIZED),
    ],
)
def test_does_not_retry_success_disabled_or_permanent_results(result):
    decision = DeliveryRetryPolicy().decide(result, attempt=1)

    assert not decision.should_retry
    assert decision.delay_seconds is None


def test_honors_bounded_provider_retry_after_hint():
    policy = DeliveryRetryPolicy(base_delay_seconds=1, max_delay_seconds=5)

    assert policy.decide(transient_result(retry_after_seconds=4), attempt=2).delay_seconds == 4
    assert policy.decide(transient_result(retry_after_seconds=20), attempt=1).delay_seconds == 5


@pytest.mark.parametrize("retry_after", [None, True, -1, float("inf"), "invalid"])
def test_ignores_invalid_provider_retry_after_hints(retry_after):
    result = transient_result(retry_after_seconds=retry_after)

    decision = DeliveryRetryPolicy().decide(result, attempt=1)

    assert decision.should_retry
    assert decision.delay_seconds == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"max_attempts": True},
        {"base_delay_seconds": 0},
        {"base_delay_seconds": float("nan")},
        {"max_delay_seconds": 0},
        {"base_delay_seconds": 2, "max_delay_seconds": 1},
    ],
)
def test_rejects_invalid_policy_configuration(kwargs):
    with pytest.raises(ValueError):
        DeliveryRetryPolicy(**kwargs)


@pytest.mark.parametrize("attempt", [0, -1, True, 1.5])
def test_rejects_invalid_attempt_number(attempt):
    with pytest.raises(ValueError):
        DeliveryRetryPolicy().decide(transient_result(), attempt=attempt)
