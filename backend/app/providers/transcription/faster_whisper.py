"""Optional local transcription used to time subtitles. Imported lazily."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.exceptions import AppError
from app.media.subtitles import Cue


class FasterWhisperTranscriber:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._model: Any = None

    def transcribe(self, audio: Path) -> list[Cue]:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise AppError("PROVIDER_NOT_CONFIGURED", "faster-whisper is not installed.") from exc
            self._model = WhisperModel(self.settings.whisper_model, device=self.settings.whisper_device,
                                       compute_type=self.settings.whisper_compute_type)
        segments, _ = self._model.transcribe(str(audio))
        return [Cue(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]
