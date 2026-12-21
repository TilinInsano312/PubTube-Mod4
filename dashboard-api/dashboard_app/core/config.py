"""Environment settings for the standalone dashboard service."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configure the dashboard without importing the Gateway."""

    dashboard_port: int = Field(default=8004, ge=1, le=65535, validation_alias="DASHBOARD_PORT")
    m3_url: str = Field(default="", validation_alias="DASHBOARD_M3_URL")
    database_url: str = Field(default="", validation_alias="DASHBOARD_DATABASE_URL")
    reports_database_url: str = Field(default="", validation_alias="REPORTS_DATABASE_URL")
    reports_enabled: bool = Field(default=True, validation_alias="REPORTS_ENABLED")
    reports_max_rows: int = Field(default=2000, ge=1, le=10000, validation_alias="REPORTS_MAX_ROWS")
    reports_max_date_range_days: int = Field(default=366, ge=1, validation_alias="REPORTS_MAX_DATE_RANGE_DAYS")
    reports_max_pdf_size_bytes: int = Field(default=5_000_000, ge=10000, le=10_000_000, validation_alias="REPORTS_MAX_PDF_SIZE_BYTES")
    reports_max_schedules_per_user: int = Field(default=20, ge=1, validation_alias="REPORTS_MAX_SCHEDULES_PER_USER")
    reports_retention_days: int = Field(default=30, ge=1, validation_alias="REPORTS_RETENTION_DAYS")
    reports_scheduler_enabled: bool = Field(default=False, validation_alias="REPORTS_SCHEDULER_ENABLED")
    reports_scheduler_interval_seconds: int = Field(default=30, ge=5, validation_alias="REPORTS_SCHEDULER_INTERVAL_SECONDS")
    reports_max_concurrent_jobs: int = Field(default=10, ge=1, le=100, validation_alias="REPORTS_MAX_CONCURRENT_JOBS")
    reports_email_enabled: bool = Field(default=False, validation_alias="REPORTS_EMAIL_ENABLED")
    reports_email_destinations: str = Field(default="", validation_alias="REPORTS_EMAIL_DESTINATIONS")
    smtp_host: str = Field(default="", validation_alias="SMTP_HOST")
    smtp_port: int = Field(default=587, ge=1, le=65535, validation_alias="SMTP_PORT")
    smtp_username: str = Field(default="", validation_alias="SMTP_USERNAME")
    smtp_password: str = Field(default="", validation_alias="SMTP_PASSWORD")
    smtp_from_email: str = Field(default="", validation_alias="SMTP_FROM_EMAIL")
    smtp_from_name: str = Field(default="PubTube", validation_alias="SMTP_FROM_NAME")
    smtp_use_tls: bool = Field(default=True, validation_alias="SMTP_USE_TLS")
    smtp_use_ssl: bool = Field(default=False, validation_alias="SMTP_USE_SSL")
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, validation_alias="SMTP_TIMEOUT_SECONDS")
    jwt_secret: str = Field(default="", validation_alias="JWT_SECRET")
    jwt_secret_file: str = Field(default="", validation_alias="JWT_SECRET_FILE")
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    jwt_issuer: str = Field(default="", validation_alias="JWT_ISSUER")
    jwt_audience: str = Field(default="", validation_alias="JWT_AUDIENCE")
    environment: str = Field(default="local", validation_alias="DASHBOARD_ENVIRONMENT")
    otel_service_name: str = Field(default="module4-dashboard", validation_alias="OTEL_SERVICE_NAME")
    otel_traces_exporter: Literal["none", "otlp"] = Field(
        default="none", validation_alias="OTEL_TRACES_EXPORTER"
    )
    otel_endpoint: str = Field(
        default="http://localhost:4318/v1/traces",
        validation_alias="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    )
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8", extra="ignore",
    )


settings = Settings()
