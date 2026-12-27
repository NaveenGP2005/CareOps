"""Typed runtime configuration loaded via pydantic-settings from `.env`."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """CareOps Core settings matching Blueprint Section 9 (zero hardcoded secrets)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    CAREOPS_ENV: Literal["local", "dev", "staging", "prod", "test"] = "local"
    SIM_SEED: int = 42
    SIM_TICK_SECONDS: int = Field(default=5, ge=1)

    DATABASE_URL: SecretStr | None = None
    DATABASE_RO_URL: SecretStr | None = None

    MQTT_HOST: str | None = None
    MQTT_PORT: int = Field(default=1883, ge=1, le=65535)
    MQTT_USER: str | None = None
    MQTT_PASS: SecretStr | None = None

    AI_MODE: Literal["OFF", "LOCAL_ONLY", "CLOUD_WITH_FALLBACK"] = "CLOUD_WITH_FALLBACK"
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GROQ_API_KEY: SecretStr | None = None
    OLLAMA_BASE_URL: str = "http://host.docker.internal:11434"
    OLLAMA_MODEL: str = "qwen3.5:2b"

    TELEGRAM_ENABLED: bool = False
    TELEGRAM_MODE: Literal["POLLING", "WEBHOOK"] = "POLLING"
    TELEGRAM_BOT_TOKEN: SecretStr | None = None
    TELEGRAM_WEBHOOK_SECRET: SecretStr | None = None
    TELEGRAM_ADMIN_IDS: str = ""

    VOICE_ENABLED: bool = False
    ASSEMBLYAI_API_KEY: SecretStr | None = None
    ASSEMBLYAI_STT_MODEL: str = "assemblyai-stt-3-7"
    ASSEMBLYAI_MAX_DAILY_SEC: int = Field(default=600, ge=0)
    ASSEMBLYAI_MAX_DAILY_TTS_CHARS: int = Field(default=10000, ge=0)

    ROBOT_SIM_MODE: Literal["LOOPBACK_2D", "GAZEBO_HEADLESS", "GAZEBO_GUI"] = "LOOPBACK_2D"
    APPROVAL_TTL_SEV1_SEC: int = Field(default=900, ge=60)
    APPROVAL_TTL_SEV2_SEC: int = Field(default=1800, ge=60)
    RECOVERY_WINDOW_SEC: int = Field(default=60, ge=1)
    RECOVERY_MAX_GAP_SEC: float = Field(default=15.0, ge=1.0)
    RECOVERY_MAX_STALENESS_SEC: float = Field(default=120.0, ge=1.0)
    SIMULATOR_BASE_URL: str | None = None
    DASHBOARD_HOST_PORT: int = Field(default=3000, ge=1, le=65535)
    CORS_ORIGINS: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:3001,http://127.0.0.1:3001"
    )

    @property
    def cors_origins_list(self) -> list[str]:
        base = [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]
        dynamic = [
            f"http://localhost:{self.DASHBOARD_HOST_PORT}",
            f"http://127.0.0.1:{self.DASHBOARD_HOST_PORT}",
        ]
        return list(dict.fromkeys([*base, *dynamic]))

    @property
    def recovery_required_ticks(self) -> int:
        return max(1, self.RECOVERY_WINDOW_SEC // max(1, self.SIM_TICK_SECONDS))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings loaded from environment / `.env`."""
    return Settings()

