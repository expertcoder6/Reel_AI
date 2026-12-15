"""Safe FFmpeg / FFprobe execution. Arguments are always a list; no shell is used."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import AppError


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int | None
    height: int | None
    has_video: bool
    has_audio: bool
    video_codec: str | None
    audio_codec: str | None


class FFmpeg:
    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", timeout: int = 900):
        self.ffmpeg, self.ffprobe, self.timeout = ffmpeg, ffprobe, timeout

    def _exec(self, argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout,
                                  cwd=cwd, check=False)
        except FileNotFoundError as exc:
            raise AppError("FFMPEG_FAILED", f"{argv[0]} is not installed.", retryable=False) from exc
        except subprocess.TimeoutExpired as exc:
            raise AppError("FFMPEG_FAILED", "Video processing timed out.") from exc

    def run(self, *args: str, cwd: Path | None = None) -> None:
        result = self._exec([self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args], cwd)
        if result.returncode != 0:
            raise AppError("FFMPEG_FAILED", details={"stderr": result.stderr[-600:]})

    def probe(self, path: Path) -> MediaInfo:
        path = Path(path)
        if not path.is_file() or path.stat().st_size == 0:
            raise AppError("MEDIA_INVALID", f"{path.name} is missing or empty.")
        result = self._exec([self.ffprobe, "-v", "error", "-print_format", "json",
                             "-show_format", "-show_streams", str(path)])
        if result.returncode != 0:
            raise AppError("MEDIA_INVALID", f"{path.name} cannot be read.")
        data = json.loads(result.stdout or "{}")
        streams = data.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not video and not audio:
            raise AppError("MEDIA_INVALID", f"{path.name} has no media streams.")
        return MediaInfo(
            duration=float(data.get("format", {}).get("duration") or 0),
            width=video.get("width") if video else None,
            height=video.get("height") if video else None,
            has_video=video is not None, has_audio=audio is not None,
            video_codec=video.get("codec_name") if video else None,
            audio_codec=audio.get("codec_name") if audio else None,
        )

    def verify_decodes(self, path: Path) -> None:
        """Decode every frame so truncated or corrupt files are caught."""
        result = self._exec([self.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                             "-i", str(path), "-f", "null", "-"])
        if result.returncode != 0 or result.stderr.strip():
            raise AppError("MEDIA_INVALID", f"{Path(path).name} failed to decode.")

    def verify_visual_quality(self, path: Path) -> None:
        """Reject clips that are effectively all black or entirely frozen."""
        for filter_name in ("blackdetect", "freezedetect"):
            if not self.has_filter(filter_name):
                raise AppError("FFMPEG_FAILED", f"FFmpeg is missing the {filter_name} filter.")
        result = self._exec([
            self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", "-i", str(path),
            "-vf", "blackdetect=d=0:pix_th=0.02:pic_th=0.98,freezedetect=n=-60dB:d=1",
            "-an", "-f", "null", "-",
        ])
        if result.returncode != 0:
            raise AppError("MEDIA_INVALID", f"{Path(path).name} failed visual analysis.")
        duration = self.probe(path).duration
        if duration <= 0:
            raise AppError("MEDIA_INVALID", f"{Path(path).name} has no usable duration.")
        black_seconds = sum(float(value) for value in re.findall(
            r"black_duration:([0-9]+(?:\.[0-9]+)?)", result.stderr))
        frozen_seconds = 0.0
        freeze_start = None
        for match in re.finditer(
            r"freeze_(start|end): ([0-9]+(?:\.[0-9]+)?)", result.stderr
        ):
            timestamp = float(match.group(2))
            if match.group(1) == "start":
                freeze_start = timestamp
            elif freeze_start is not None:
                frozen_seconds += max(0.0, timestamp - freeze_start)
                freeze_start = None
        if freeze_start is not None:
            frozen_seconds += max(0.0, duration - freeze_start)
        if black_seconds / duration >= 0.95:
            raise AppError("MEDIA_INVALID", f"{Path(path).name} is almost entirely black.")
        if frozen_seconds / duration >= 0.98:
            raise AppError("MEDIA_INVALID", f"{Path(path).name} is almost entirely frozen.")

    def has_filter(self, name: str) -> bool:
        output = self._exec([self.ffmpeg, "-hide_banner", "-filters"]).stdout
        return any(line.split()[1:2] == [name] for line in output.splitlines())
