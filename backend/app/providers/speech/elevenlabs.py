"""ElevenLabs text-to-speech. Docs checked 2026-12-04."""
from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import Capabilities, ProviderInfo, SpeechProvider
from app.providers.http import ProviderHTTP


class ElevenLabsSpeech(SpeechProvider):
    extension = "mp3"

    def __init__(self, settings: Settings, transport=None):
        self.default_voice = settings.elevenlabs_voice_id
        self.info = ProviderInfo(
            "elevenlabs", "speech", settings.elevenlabs_model, settings.elevenlabs_billing,
            Capabilities(("tts",), notes="Check your plan's commercial-use terms."),
            settings.missing_for("elevenlabs"))
        self.http = ProviderHTTP("elevenlabs", settings.elevenlabs_base_url,
                                 {"xi-api-key": settings.elevenlabs_api_key.get_secret_value()},
                                 settings.provider_timeout_seconds, settings.max_provider_retries, transport)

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
