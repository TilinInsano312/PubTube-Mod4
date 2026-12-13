"""Centralized settings for the PubTube API Gateway."""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or ``.env``."""

    app_name: str = Field(
        default="PubTube API Gateway",
        validation_alias="GATEWAY_APP_NAME",
    )
    environment: str = Field(
        default="local",
        validation_alias="GATEWAY_ENVIRONMENT",
    )
    app_version: str = Field(
        default="0.1.0",
        validation_alias="GATEWAY_APP_VERSION",
    )
    gateway_port: int = Field(default=8000, validation_alias="GATEWAY_PORT")
    cors_origins: str = Field(default="", validation_alias="GATEWAY_CORS_ORIGINS")

    dashboard_url: str = Field(
        default="http://localhost:8004",
        validation_alias="DASHBOARD_URL",
    )

    module1_url: str = Field(
        default="http://localhost:8001",
        validation_alias="MODULE1_URL",
    )
    module2_url: str = Field(
        default="http://localhost:8002",
        validation_alias="MODULE2_URL",
    )
    module3_url: str = Field(
        default="http://localhost:8003",
        validation_alias="MODULE3_URL",
    )

    events_source: Literal["mock", "rabbitmq"] = Field(
        default="mock",
        validation_alias="EVENTS_SOURCE",
    )
    timeline_database_url: str = Field(default="", validation_alias="GATEWAY_TIMELINE_DATABASE_URL")
    event_owner_contract_enabled: bool = Field(default=False, validation_alias="GATEWAY_EVENT_OWNER_CONTRACT_ENABLED")
    event_owner_trusted_sources: str = Field(default="", validation_alias="GATEWAY_EVENT_OWNER_TRUSTED_SOURCES")
    events_heartbeat_seconds: float = Field(
        default=15.0,
        gt=0,
        validation_alias="EVENTS_HEARTBEAT_SECONDS",
    )
    events_stream_retry_milliseconds: int = Field(
        default=3000,
        ge=100,
        validation_alias="EVENTS_STREAM_RETRY_MILLISECONDS",
    )
    events_replay_size: int = Field(
        default=256,
        ge=1,
        validation_alias="EVENTS_REPLAY_SIZE",
    )
    events_subscription_queue_size: int = Field(
        default=128,
        ge=1,
        validation_alias="EVENTS_SUBSCRIPTION_QUEUE_SIZE",
    )
    events_mock_interval_seconds: float = Field(
        default=0.0,
        ge=0,
        validation_alias="EVENTS_MOCK_INTERVAL_SECONDS",
    )
    rabbitmq_url: str = Field(
        default="",
        validation_alias="RABBITMQ_URL",
    )
    rabbitmq_exchange: str = Field(
        default="pubtube.events",
        validation_alias="RABBITMQ_EXCHANGE",
    )
    rabbitmq_queue: str = Field(
        default="pubtube.gateway.module4",
        validation_alias="RABBITMQ_QUEUE",
    )
    rabbitmq_routing_keys: str = Field(
        default="m1.video.uploaded,m1.metadata.updated,m3.publish.scheduled,m3.publish.completed,m3.publish.failed",
        validation_alias="RABBITMQ_ROUTING_KEYS",
    )
    rabbitmq_prefetch_count: int = Field(
        default=50,
        ge=1,
        validation_alias="RABBITMQ_PREFETCH_COUNT",
    )
    rabbitmq_reconnect_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias="RABBITMQ_RECONNECT_SECONDS",
    )

    upstream_connect_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias="UPSTREAM_CONNECT_TIMEOUT_SECONDS",
    )
    upstream_read_timeout_seconds: float = Field(
        default=30.0,
        gt=0,
        validation_alias="UPSTREAM_READ_TIMEOUT_SECONDS",
    )
    upstream_write_timeout_seconds: float = Field(
        default=300.0,
        gt=0,
        validation_alias="UPSTREAM_WRITE_TIMEOUT_SECONDS",
    )
    upstream_pool_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias="UPSTREAM_POOL_TIMEOUT_SECONDS",
    )

    notifications_url: str = Field(default="http://localhost:8005", validation_alias="NOTIFICATIONS_URL")

    jwt_secret: str = Field(default="", validation_alias="JWT_SECRET")
    jwt_secret_file: str = Field(default="", validation_alias="JWT_SECRET_FILE")
    jwt_issuer: str = Field(default="", validation_alias="JWT_ISSUER")
    jwt_audience: str = Field(default="", validation_alias="JWT_AUDIENCE")
    auth_rate_limit_requests: int = Field(default=10, ge=1, validation_alias="AUTH_RATE_LIMIT_REQUESTS")
    auth_rate_limit_window_seconds: float = Field(default=60, gt=0, validation_alias="AUTH_RATE_LIMIT_WINDOW_SECONDS")
    jwt_algorithm: str = Field(
        default="HS256",
        validation_alias="JWT_ALGORITHM",
    )
    public_test_routes: bool = Field(
        default=False,
        validation_alias="GATEWAY_PUBLIC_TEST_ROUTES",
    )

    rate_limit_requests: int = Field(
        default=60,
        ge=1,
        validation_alias=AliasChoices(
            "RATE_LIMIT_REQUESTS",
            "RATE_LIMIT_MAX_REQUESTS",
        ),
    )
    rate_limit_window_seconds: float = Field(
        default=60.0,
        gt=0,
        validation_alias="RATE_LIMIT_WINDOW_SECONDS",
    )
    trusted_proxy_ips: str = Field(
        default="",
        validation_alias="TRUSTED_PROXY_IPS",
    )

    otel_service_name: str = Field(
        default="module4-gateway",
        validation_alias="OTEL_SERVICE_NAME",
    )
    otel_traces_exporter: str = Field(
        default="none",
        validation_alias="OTEL_TRACES_EXPORTER",
    )
    otel_exporter_otlp_traces_endpoint: str = Field(
        default="",
        validation_alias="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    )
    otel_traces_sampler: str = Field(
        default="always_on",
        validation_alias="OTEL_TRACES_SAMPLER",
    )
    otel_traces_sampler_arg: str = Field(
        default="",
        validation_alias="OTEL_TRACES_SAMPLER_ARG",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def load_jwt_secret_file(self) -> "Settings":
        if self.jwt_secret_file:
            self.jwt_secret = Path(self.jwt_secret_file).read_text(encoding="utf-8").strip()
            if not self.jwt_secret:
                raise ValueError("JWT_SECRET_FILE is empty")
        return self

    @property
    def rabbitmq_routing_key_list(self) -> tuple[str, ...]:
        """Return configured RabbitMQ topic bindings without empty entries."""

        return tuple(
            routing_key.strip()
            for routing_key in self.rabbitmq_routing_keys.split(",")
            if routing_key.strip()
        )


settings = Settings()
