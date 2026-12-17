"""Environment configuration. Secrets are read here and never serialised to API responses."""
from __future__ import annotations

import math
import os
from collections.abc import Mapping
from functools import lru_cache
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator

Billing = Literal["", "free", "trial", "paid"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    app_env: str = "development"
    app_debug: bool = False
    app_name: str = "Reel AI"
    cors_origins: str = "http://localhost:3000"

    database_url: str = "postgresql+psycopg://reelai:reelai_password@postgres:5432/reelai"
    redis_url: str = "redis://redis:6379/0"

    llm_provider: str = "mock"
    image_provider: str = "mock"
    video_provider: str = "mock"
    avatar_provider: str = "mock"
    speech_provider: str = "mock"
    transcription_provider: str = "none"

    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_billing: Billing = ""

    agnes_api_key: SecretStr = SecretStr("")
    agnes_base_url: str = "https://apihub.agnes-ai.com/v1"
    agnes_video_model: str = ""
    agnes_image_model: str = ""
    agnes_billing: Billing = ""
    agnes_cost_per_second: float | None = None

    byteplus_api_key: SecretStr = SecretStr("")
    byteplus_base_url: str = "https://ark.ap-southeast.bytepluses.com/api/v3"
    byteplus_video_model: str = ""
    byteplus_image_model: str = ""
    byteplus_billing: Billing = ""
    byteplus_min_duration: int = 4
    byteplus_max_duration: int = 12
    byteplus_resolutions: str = "480p,720p"
    byteplus_cost_per_second: float | None = None

    magic_hour_api_key: SecretStr = SecretStr("")
    magic_hour_base_url: str = "https://api.magichour.ai"
    magic_hour_billing: Billing = ""
    enable_magic_hour_lip_sync: bool = False
    magic_hour_lip_sync_credits_per_frame: float | None = None

    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_base_url: str = "https://api.elevenlabs.io"
    elevenlabs_model: str = "eleven_multilingual_v2"
    elevenlabs_voice_id: str = ""
    elevenlabs_billing: Billing = ""
    elevenlabs_credits_per_character: float | None = None

    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"

    storage_backend: Literal["local"] = "local"
    storage_root: str = "/app/storage"

    max_upload_size_mb: int = 50
    max_video_duration_seconds: int = 60
    max_scenes_per_project: int = 20
    max_scene_duration_seconds: int = 12
    max_provider_calls_per_job: int = 100
    max_download_size_mb: int = 500

    enable_paid_providers: bool = False
    allow_automatic_paid_fallback: bool = False
    require_paid_generation_approval: bool = True

    provider_timeout_seconds: float = 120
    provider_connect_timeout_seconds: float = 10
    provider_read_timeout_seconds: float | None = None
    provider_write_timeout_seconds: float | None = None
    provider_pool_timeout_seconds: float = 10
    max_provider_retries: int = 2
    provider_poll_interval_seconds: float = 10
    provider_task_timeout_seconds: int = 1800
    quota_cooldown_seconds: int = 3600
    rate_limit_per_minute: int = 20

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    @property
    def provider_http_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            connect=self.provider_connect_timeout_seconds,
            read=self.provider_read_timeout_seconds or self.provider_timeout_seconds,
            write=self.provider_write_timeout_seconds or self.provider_timeout_seconds,
            pool=self.provider_pool_timeout_seconds,
        )

    @field_validator("agnes_cost_per_second", "byteplus_cost_per_second",
                     "elevenlabs_credits_per_character",
                     "magic_hour_lip_sync_credits_per_frame", "provider_read_timeout_seconds",
                     "provider_write_timeout_seconds", mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        return None if value == "" else value

    @field_validator("magic_hour_lip_sync_credits_per_frame")
    @classmethod
    def _positive_lip_sync_rate(cls, value: float | None) -> float | None:
        if value is not None and value <= 0:
            raise ValueError("Magic Hour Lip Sync credits per frame must be positive when configured.")
        return value

    @field_validator("elevenlabs_credits_per_character")
    @classmethod
    def _positive_elevenlabs_rate(cls, value: float | None) -> float | None:
        if value is not None and (value <= 0 or not math.isfinite(value)):
            raise ValueError("ElevenLabs credits per character must be positive when configured.")
        return value

    @field_validator("provider_timeout_seconds", "provider_connect_timeout_seconds",
                     "provider_read_timeout_seconds", "provider_write_timeout_seconds",
                     "provider_pool_timeout_seconds")
    @classmethod
    def _positive_provider_timeout(cls, value: float | None) -> float | None:
        if value is not None and (value <= 0 or not math.isfinite(value)):
            raise ValueError("Provider timeouts must be positive and finite.")
        return value

    @field_validator("allow_automatic_paid_fallback")
    @classmethod
    def _no_fallback(cls, value: bool) -> bool:
        if value:
            raise ValueError("Automatic paid fallback is not implemented; keep this false.")
        return value

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        values = {name: env[name.upper()] for name in cls.model_fields if name.upper() in env}
        # An empty string means "use the default" for non-string fields.
        for name in list(values):
            if values[name] == "" and cls.model_fields[name].annotation in (int, float, bool):
                del values[name]
        return cls.model_validate(values)

    def validate_feature_configuration(self) -> None:
        """Fail startup when an explicitly enabled feature cannot be executed."""
        if not self.enable_magic_hour_lip_sync:
            return
        problems = []
        if self.video_provider != "magic_hour":
            problems.append("VIDEO_PROVIDER must be magic_hour")
        if self.avatar_provider != "magic_hour":
            problems.append("AVATAR_PROVIDER must be magic_hour")
        if self.speech_provider != "elevenlabs":
            problems.append("SPEECH_PROVIDER must be elevenlabs")
        missing = self.missing_for("magic_hour") + self.missing_for("elevenlabs")
        if missing:
            problems.append("missing credentials/configuration: " + ", ".join(missing))
        if problems:
            raise ValueError("ENABLE_MAGIC_HOUR_LIP_SYNC=true is not usable: " + "; ".join(problems))

    def missing_for(self, provider: str) -> list[str]:
        """Names of unset variables a provider needs (values are never returned)."""
        needed = {
            "gemini": ["gemini_api_key", "gemini_model"],
            "agnes_video": ["agnes_api_key", "agnes_video_model"],
            "agnes_image": ["agnes_api_key", "agnes_image_model"],
            "byteplus_video": ["byteplus_api_key", "byteplus_video_model"],
            "byteplus_image": ["byteplus_api_key", "byteplus_image_model"],
            "magic_hour": ["magic_hour_api_key"],
            "elevenlabs": ["elevenlabs_api_key", "elevenlabs_voice_id", "elevenlabs_model"],
        }.get(provider, [])
        missing = []
        for name in needed:
            value = getattr(self, name)
            if isinstance(value, SecretStr):
                value = value.get_secret_value()
            if not value:
                missing.append(name.upper())
        return missing


@lru_cache
def get_settings() -> Settings:
    settings = Settings.from_env()
    settings.validate_feature_configuration()
    return settings
