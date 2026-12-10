"""Low-cardinality Prometheus metrics for Gateway HTTP traffic."""

from starlette.requests import Request

from prometheus_client import REGISTRY, Counter, Gauge, Histogram


METRICS_REGISTRY = REGISTRY


REQUESTS = Counter(
    "pubtube_gateway_requests_total",
    "HTTP requests handled by the PubTube Gateway.",
    ("method", "route", "status_class"),
)
REQUEST_DURATION = Histogram(
    "pubtube_gateway_request_duration_seconds",
    "HTTP request duration in seconds for the PubTube Gateway.",
    ("method", "route"),
)
EVENT_STREAM_CONNECTIONS = Gauge(
    "pubtube_gateway_event_stream_connections",
    "Currently active event stream connections.",
    ("transport",),
)
EVENTS_STREAMED = Counter(
    "pubtube_gateway_events_streamed_total",
    "Events delivered through the Gateway event stream.",
    ("event_type",),
)
EVENT_STREAM_ERRORS = Counter(
    "pubtube_gateway_event_stream_errors_total",
    "Errors encountered while consuming or serving the Gateway event stream.",
    ("transport", "error_code"),
)
EVENT_LAG = Histogram(
    "pubtube_gateway_event_lag_seconds",
    "Age in seconds of events when delivered through the Gateway event stream.",
    ("event_type",),
)


def status_class(status_code: int) -> str:
    """Return a bounded status class for an HTTP status code."""

    category = status_code // 100
    if category in {2, 3, 4, 5}:
        return f"{category}xx"
    return "other"


def normalized_route(request: Request) -> str:
    """Get a route template, never a concrete path containing user input."""

    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"
