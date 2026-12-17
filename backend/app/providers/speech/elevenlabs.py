"""ElevenLabs text-to-speech. Docs checked 2026-12-04."""
from __future__ import annotations

import math
from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import Capabilities, ProviderInfo, SpeechProvider
from app.providers.http import ProviderHTTP


class ElevenLabsSpeech(SpeechProvider):
    extension = "mp3"
    # Published ElevenAPI self-serve credit multipliers. Unknown models and
    # account/voice-specific pricing require an explicit operator override.
    MODEL_CREDITS_PER_CHARACTER = {
        "eleven_v4": 1.0,
        "eleven_v3": 1.0,
        "eleven_multilingual_v2": 1.0,
        "eleven_v4_turbo": 0.5,
        "eleven_v3_conversational": 0.5,
        "eleven_flash_v2_5": 0.5,
        "eleven_turbo_v2_5": 0.5,
        "eleven_flash_v2": 0.5,
        "eleven_turbo_v2": 0.5,
    }

    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.default_voice = settings.elevenlabs_voice_id
        self.info = ProviderInfo(
            "elevenlabs", "speech", settings.elevenlabs_model, settings.elevenlabs_billing,
            Capabilities(("tts",), notes="Check your plan's commercial-use terms."),
            settings.missing_for("elevenlabs"))
        self.http = ProviderHTTP("elevenlabs", settings.elevenlabs_base_url,
                                 {"xi-api-key": settings.elevenlabs_api_key.get_secret_value()},
                                 settings.provider_http_timeout, settings.max_provider_retries, transport)

    def estimate_credits(self, input_characters: int) -> int | float | None:
        """Estimate TTS credit usage from the configured model's published API rate."""
        if input_characters < 0:
            raise AppError("VALIDATION_ERROR", "TTS character count cannot be negative.")
        rate = (self.settings.elevenlabs_credits_per_character
                if self.settings.elevenlabs_credits_per_character is not None
                else self.MODEL_CREDITS_PER_CHARACTER.get(self.info.model))
        if rate is None:
            return None
        estimate = input_characters * rate
        if not math.isfinite(estimate):
            raise AppError("PROVIDER_BAD_RESPONSE", "ElevenLabs cost estimate is not finite.")
        return int(estimate) if estimate.is_integer() else estimate

    def synthesize(self, text: str, language: str, voice_id: str, out: Path) -> None:
        voice = voice_id or self.default_voice
        if not voice.isalnum():
            raise AppError("VALIDATION_ERROR", "Invalid voice ID.")
        response = self.http.request(
            "POST", f"/v1/text-to-speech/{voice}", params={"output_format": "mp3_44100_128"},
            json={"text": text, "model_id": self.info.model})
        if not response.content:
            raise AppError("PROVIDER_BAD_RESPONSE", "No audio was returned.")
        out.write_bytes(response.content)

    def check_connection(self) -> str:
        self.http.request("GET", f"/v1/voices/{self.default_voice}")
        return "The API key and voice ID were accepted."
