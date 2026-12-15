from __future__ import annotations

from pathlib import Path

from app.media.composer import target_size
from app.media.ffmpeg import FFmpeg
from app.providers import mock_media
from app.providers.base import AvatarProvider, AvatarRequest, Capabilities, ProviderInfo, TaskStatus


class MockAvatar(AvatarProvider):
    """Still image plus narration. It performs no lip-sync."""

    def __init__(self, ff: FFmpeg, workdir: Path):
        self.ff, self.workdir = ff, workdir
        self.info = ProviderInfo("mock_avatar", "avatar", "mock", "free",
                                 Capabilities(("talking_photo",), min_duration=0.1, max_duration=300,
                                              reference_images=True), verification="mock")
        self.submissions = 0

    def submit(self, request: AvatarRequest) -> str:
        self.submissions += 1
        return mock_media.encode_task({"i": str(request.image), "s": str(request.audio),
                                       "d": request.audio_duration, "a": request.aspect_ratio,
                                       "r": request.resolution, "k": request.idempotency_key})

    def poll(self, task_id: str) -> TaskStatus:
        task = mock_media.decode_task(task_id)
        w, h = target_size(task["a"], task["r"])
        self.workdir.mkdir(parents=True, exist_ok=True)
        out = self.workdir / f"avatar_{mock_media.colour(task_id)}.mp4"
        self.ff.run("-loop", "1", "-i", task["i"], "-i", task["s"], "-t", f"{task['d']:.3f}",
                    "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps=24,format=yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out))
        return TaskStatus("succeeded", result_path=out)
