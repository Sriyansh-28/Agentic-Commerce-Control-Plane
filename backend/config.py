"""Runtime settings. Every value comes from the environment (see .env.example)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_AUDIT_KEY = "dev-only-audit-key"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"

    database_url: str = "postgresql://agentguard:agentguard@localhost:5432/agentguard"
    # Serverless hosts freeze between requests, so pooled connections go stale.
    # Use Neon's pooled URL there and keep no pool in this process.
    database_pool: bool = True

    audit_hmac_key: SecretStr = SecretStr(DEV_AUDIT_KEY)

    payment_provider: Literal["simulated", "razorpay"] = "simulated"
    razorpay_key_id: str | None = None
    razorpay_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None
    payment_timeout_seconds: float = Field(default=8.0, gt=0)

    demo_enabled: bool = False
    demo_session_minutes: int = Field(default=60, gt=0)
    demo_sessions_per_ip_per_hour: int = Field(default=20, gt=0)
    # Per API key: every request, and the ones that may call the LLM.
    requests_per_minute: int = Field(default=60, gt=0)
    agent_requests_per_minute: int = Field(default=20, gt=0)

    # Number of proxies in front of the app that append to X-Forwarded-For.
    # 0 means the header is ignored, because anyone can send it.
    trusted_proxy_hops: int = Field(default=0, ge=0)

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def sqlalchemy_url(self) -> str:
        """Accept the postgres:// and postgresql:// forms hosts hand out."""
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                return "postgresql+psycopg://" + self.database_url[len(prefix) :]
        return self.database_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def fail_closed(self) -> "Settings":
        if self.payment_provider == "razorpay":
            missing = [
                name
                for name in (
                    "razorpay_key_id",
                    "razorpay_key_secret",
                    "razorpay_webhook_secret",
                )
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(
                    "PAYMENT_PROVIDER=razorpay also needs "
                    + ", ".join(m.upper() for m in missing)
                )
            # Demo visitors are anonymous, so they must never reach real money.
            if self.demo_enabled and not self.razorpay_key_id.startswith("rzp_test_"):
                raise ValueError("DEMO_ENABLED=true needs Razorpay test keys.")

        if self.environment == "production":
            key = self.audit_hmac_key.get_secret_value()
            if key == DEV_AUDIT_KEY or len(key) < 32:
                raise ValueError(
                    "AUDIT_HMAC_KEY must be a random value of 32+ characters "
                    "in production."
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
