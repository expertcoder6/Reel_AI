"""Builds exactly the configured providers. There is deliberately no fallback chain."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.exceptions import AppError
from app.media.ffmpeg import FFmpeg
from app.providers.avatar.magic_hour import MagicHourAvatar
from app.providers.avatar.mock import MockAvatar
from app.providers.base import Provider
from app.providers.image.mock import MockImage
from app.providers.image.openai_compatible import OpenAIStyleImage
from app.providers.llm.gemini import GeminiLLM
from app.providers.llm.mock import MockLLM
from app.providers.speech.elevenlabs import ElevenLabsSpeech
from app.providers.speech.mock import MockSpeech
from app.providers.transcription.faster_whisper import FasterWhisperTranscriber
from app.providers.video.agnes import AgnesVideo
from app.providers.video.byteplus import BytePlusVideo
from app.providers.video.magic_hour import MagicHourVideo
from app.providers.video.mock import MockVideo

KINDS = ("llm", "image", "video", "avatar", "speech")
log = logging.getLogger(__name__)


class ProviderRegistry:
    def __init__(self, settings: Settings, ff: FFmpeg, workdir: Path, overrides: dict | None = None):
        mock_dir = Path(workdir) / "mock"
        self.factories: dict[str, dict[str, Any]] = {
            "llm": {"mock": MockLLM, "gemini": lambda: GeminiLLM(settings)},
            "image": {"mock": lambda: MockImage(ff), "none": lambda: None,
                      "agnes": lambda: OpenAIStyleImage(settings, "agnes"),
                      "byteplus": lambda: OpenAIStyleImage(settings, "byteplus")},
            "video": {"mock": lambda: MockVideo(ff, mock_dir), "agnes": lambda: AgnesVideo(settings),
                      "byteplus": lambda: BytePlusVideo(settings),
                      "magic_hour": lambda: MagicHourVideo(settings)},
            "avatar": {"mock": lambda: MockAvatar(ff, mock_dir), "magic_hour": lambda: MagicHourAvatar(settings)},
            "speech": {"mock": lambda: MockSpeech(ff), "elevenlabs": lambda: ElevenLabsSpeech(settings)},
        }
        self.selected = {kind: getattr(settings, f"{kind}_provider") for kind in KINDS}
        self.transcriber = (FasterWhisperTranscriber(settings)
                            if settings.transcription_provider == "faster_whisper" else None)
        self._cache: dict[str, Provider | None] = dict(overrides or {})

    def get(self, kind: str) -> Any:
        """The configured adapter for this kind; None only for IMAGE_PROVIDER=none."""
        if kind not in self._cache:
            name = self.selected[kind]
            factory = self.factories[kind].get(name)
            if factory is None:
                raise AppError("PROVIDER_NOT_CONFIGURED", f"Unknown {kind} provider: {name}")
            provider = factory()
            self._cache[kind] = provider
            if provider is None:
                log.info("Provider selected kind=%s selected=%s adapter=none mode=disabled", kind, name)
            else:
                mode = "mock" if provider.info.is_mock else "real"
                log.info("Provider selected kind=%s selected=%s provider=%s adapter=%s mode=%s",
                         kind, name, provider.info.name, type(provider).__name__, mode)
        return self._cache[kind]
