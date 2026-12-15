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
