from functools import lru_cache
from typing import Annotated

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CloudSleuth API"
    app_version: str = "0.1.0"
    environment: str = Field(default="development", alias="ENVIRONMENT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Required database URL — never hardcoded with credentials.
    database_url: str = Field(alias="DATABASE_URL")

    backend_host: str = Field(default="0.0.0.0", alias="BACKEND_HOST")
    backend_port: int = Field(default=8000, alias="BACKEND_PORT")
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"],
        alias="BACKEND_CORS_ORIGINS",
    )
    api_auth_key: SecretStr | None = Field(default=None, alias="API_AUTH_KEY")

    # Authentication & RBAC settings
    auth_enforce: bool = Field(default=True, alias="AUTH_ENFORCE")
    auth_registration_enabled: bool = Field(default=True, alias="AUTH_REGISTRATION_ENABLED")
    auth_session_ttl_minutes: int = Field(default=480, alias="AUTH_SESSION_TTL_MINUTES")
    auth_cookie_secure: bool = Field(default=False, alias="AUTH_COOKIE_SECURE")
    auth_rate_limit_max_attempts: int = Field(default=5, alias="AUTH_RATE_LIMIT_MAX_ATTEMPTS")
    auth_rate_limit_window_seconds: int = Field(
        default=60, alias="AUTH_RATE_LIMIT_WINDOW_SECONDS"
    )
    max_request_body_bytes: int = Field(default=1_048_576, alias="MAX_REQUEST_BODY_BYTES")
    api_rate_limit_per_minute: int = Field(default=120, alias="API_RATE_LIMIT_PER_MINUTE")
    auth_require_email_verification: bool = Field(
        default=True, alias="AUTH_REQUIRE_EMAIL_VERIFICATION"
    )
    email_verification_ttl_minutes: int = Field(
        default=60, alias="EMAIL_VERIFICATION_TTL_MINUTES"
    )
    password_reset_ttl_minutes: int = Field(
        default=30, alias="PASSWORD_RESET_TTL_MINUTES"
    )
    app_base_url: str = Field(default="http://localhost:3000", alias="APP_BASE_URL")

    # Optional SMTP settings for verification & password-reset emails
    smtp_host: str | None = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: str | None = Field(
        default=None, validation_alias=AliasChoices("SMTP_USERNAME", "SMTP_USER")
    )
    smtp_password: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("SMTP_PASSWORD", "SMTP_PASS")
    )
    smtp_from_email: str = Field(
        default="noreply@cloudsleuth.local",
        validation_alias=AliasChoices("SMTP_FROM_EMAIL", "SMTP_FROM"),
    )
    smtp_use_tls: bool = Field(default=False, alias="SMTP_USE_TLS")
    smtp_use_ssl: bool = Field(default=True, alias="SMTP_USE_SSL")

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.environment.strip().lower() == "production" and not self.auth_enforce:
            raise ValueError("AUTH_ENFORCE must be true in production environment.")
        if (
            self.smtp_host
            and self.smtp_host.strip().lower() == "smtp.resend.com"
            and self.smtp_from_email == "noreply@cloudsleuth.local"
        ):
            self.smtp_from_email = "onboarding@resend.dev"
        return self

    # AI Investigation Engine settings (never exposed to frontend)
    llm_provider: str = Field(default="openai_compatible", alias="LLM_PROVIDER")
    llm_base_url: str = Field(default="https://api.openai.com/v1", alias="LLM_BASE_URL")
    llm_model: str = Field(default="gpt-4o-mini", alias="LLM_MODEL")
    llm_api_key: SecretStr | None = Field(default=None, alias="LLM_API_KEY")
    llm_timeout_seconds: float = Field(default=30.0, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=2, alias="LLM_MAX_RETRIES")
    investigation_tool_timeout_seconds: float = Field(
        default=10.0, alias="INVESTIGATION_TOOL_TIMEOUT_SECONDS"
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
