from __future__ import annotations

from pathlib import Path

from app.media.ffmpeg import FFmpeg
from app.providers.base import Capabilities, ProviderInfo, SpeechProvider


class MockSpeech(SpeechProvider):
    """A quiet tone whose length follows the word count."""

    extension = "wav"

    def __init__(self, ff: FFmpeg):
        self.ff = ff
        self.info = ProviderInfo("mock_speech", "speech", "mock", "free", Capabilities(("tts",)),
                                 verification="mock")

    def synthesize(self, text: str, language: str, voice_id: str, out: Path) -> None:
        duration = max(1.0, len(text.split()) / 2.5)
        self.ff.run("-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=44100:duration={duration:.2f}",
                    "-af", "volume=0.2", str(out))
