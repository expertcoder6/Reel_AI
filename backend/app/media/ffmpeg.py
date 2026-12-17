"""Safe FFmpeg / FFprobe execution. Arguments are always a list; no shell is used."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from app.core.exceptions import AppError


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int | None
    height: int | None
    has_video: bool
    has_audio: bool
    video_codec: str | None
    audio_codec: str | None
    audio_stream_count: int = 0
    audio_duration: float | None = None
    video_duration: float | None = None
    video_start_time: float | None = None
    audio_start_time: float | None = None
    frame_rate: float | None = None
    sample_rate: int | None = None
    audio_channels: int | None = None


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
        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
        audio = audio_streams[0] if audio_streams else None
        if not video and not audio:
            raise AppError("MEDIA_INVALID", f"{path.name} has no media streams.")
        try:
            frame_rate = float(Fraction(video.get("avg_frame_rate") or video.get("r_frame_rate"))) if video else None
        except (TypeError, ValueError, ZeroDivisionError):
            frame_rate = None
        try:
            sample_rate = int(audio["sample_rate"]) if audio and audio.get("sample_rate") else None
        except (TypeError, ValueError):
            sample_rate = None
        try:
            channels = int(audio["channels"]) if audio and audio.get("channels") else None
        except (TypeError, ValueError):
            channels = None
        container_duration = _number(data.get("format", {}).get("duration")) or 0.0
        audio_duration = _number(audio.get("duration")) if audio else None
        video_duration = _number(video.get("duration")) if video else None
        return MediaInfo(
            duration=container_duration,
            width=video.get("width") if video else None,
            height=video.get("height") if video else None,
            has_video=video is not None, has_audio=audio is not None,
            video_codec=video.get("codec_name") if video else None,
            audio_codec=audio.get("codec_name") if audio else None,
            audio_stream_count=len(audio_streams),
            audio_duration=(audio_duration or container_duration) if audio else None,
            video_duration=(video_duration or container_duration) if video else None,
            video_start_time=_number(video.get("start_time")) if video else None,
            audio_start_time=_number(audio.get("start_time")) if audio else None,
            frame_rate=frame_rate,
            sample_rate=sample_rate,
            audio_channels=channels,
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
