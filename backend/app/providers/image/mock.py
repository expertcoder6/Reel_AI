from __future__ import annotations

from pathlib import Path

from app.media.ffmpeg import FFmpeg
from app.providers import mock_media
from app.providers.base import Capabilities, ImageProvider, ProviderInfo


class MockImage(ImageProvider):
    def __init__(self, ff: FFmpeg):
        self.ff = ff
        self.info = ProviderInfo("mock_image", "image", "mock", "free", Capabilities(("text_to_image",)),
                                 verification="mock")

    def generate_image(self, prompt: str, aspect_ratio: str, out: Path) -> None:
        mock_media.render_image(self.ff, prompt, aspect_ratio, out)
