from __future__ import annotations

from pathlib import Path

from app.media.ffmpeg import FFmpeg
from app.providers import mock_media
from app.providers.base import Capabilities, ProviderInfo, TaskStatus, VideoProvider, VideoRequest


class MockVideo(VideoProvider):
    def __init__(self, ff: FFmpeg, workdir: Path):
        self.ff, self.workdir = ff, workdir
        self.info = ProviderInfo("mock_video", "video", "mock", "free",
                                 Capabilities(("text_to_video",), reference_images=False),
                                 verification="mock")
        self.submissions = 0

    def submit(self, request: VideoRequest) -> str:
        self.submissions += 1
        return mock_media.encode_task({"p": request.prompt[:80], "d": request.duration,
                                       "a": request.aspect_ratio, "r": request.resolution,
                                       "n": self.submissions})

    def poll(self, task_id: str) -> TaskStatus:
        task = mock_media.decode_task(task_id)
        self.workdir.mkdir(parents=True, exist_ok=True)
        out = self.workdir / f"video_{mock_media.colour(task_id)}.mp4"
        mock_media.render_clip(self.ff, task["p"], task["a"], task["r"], task["d"], out)
        return TaskStatus("succeeded", result_path=out)
