"""Magic Hour AI Talking Photo: a portrait animated to an audio track.

This is NOT a full-body avatar generator. Docs checked 2026-12-04.
"""
from __future__ import annotations

import math
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import AvatarProvider, AvatarRequest, Capabilities, ProviderInfo, TaskStatus
from app.providers.http import ProviderHTTP, classify, require


class MagicHourAvatar(AvatarProvider):
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.info = ProviderInfo(
            "magic_hour", "avatar", "ai-talking-photo", settings.magic_hour_billing,
            Capabilities(("talking_photo", "lip_sync"), resolutions=("480p",), min_duration=0.1,
                         max_duration=300, reference_images=True,
                         notes="Talking Photo uses supplied audio; Lip Sync replaces dialogue in supplied video."),
            settings.missing_for("magic_hour"))
        self.http = ProviderHTTP("magic_hour", settings.magic_hour_base_url,
                                 {"Authorization": f"Bearer {settings.magic_hour_api_key.get_secret_value()}"},
                                 settings.provider_http_timeout, settings.max_provider_retries, transport)
        self.upload_client = httpx.Client(timeout=settings.provider_http_timeout, transport=transport)

    def _upload(self, image: Path, audio: Path) -> tuple[str, str]:
        files = [("image", image), ("audio", audio)]
        data = self.http.json("POST", "/v1/files/upload-urls", idempotent=True, json={
            "items": [{"type": kind, "extension": p.suffix.lstrip(".").lower()} for kind, p in files]})
        paths = []
        for index, (_, source) in enumerate(files):
            url = require(data, "items", index, "upload_url")
            if not url.startswith("https://"):
                raise AppError("PROVIDER_BAD_RESPONSE", "Upload URL is not HTTPS.")
            try:
                response = self.upload_client.put(url, content=source.read_bytes())
            except httpx.HTTPError as exc:
                raise AppError("PROVIDER_UNAVAILABLE", safe_to_resubmit=True) from exc
            if not response.is_success:
                raise classify(response, "magic_hour")
            paths.append(require(data, "items", index, "file_path"))
        return paths[0], paths[1]

    def _upload_video_audio(self, video: Path, audio: Path) -> tuple[str, str]:
        files = [("video", video), ("audio", audio)]
        data = self.http.json("POST", "/v1/files/upload-urls", idempotent=True, json={
            "items": [{"type": kind, "extension": source.suffix.lstrip(".").lower()}
                      for kind, source in files]})
        paths = []
        for index, (_, source) in enumerate(files):
            url = require(data, "items", index, "upload_url")
            if not isinstance(url, str) or not url.startswith("https://"):
                raise AppError("PROVIDER_BAD_RESPONSE", "Upload URL is not HTTPS.")
            try:
                response = self.upload_client.put(url, content=source.read_bytes())
            except httpx.HTTPError as exc:
                raise AppError("PROVIDER_UNAVAILABLE", safe_to_resubmit=True) from exc
            if not response.is_success:
                raise classify(response, "magic_hour")
            paths.append(require(data, "items", index, "file_path"))
        return paths[0], paths[1]

    def estimate_lip_sync_credits(self, duration: float, max_fps: int = 12) -> int | None:
        if duration <= 0 or max_fps < 1:
            raise AppError("UNSUPPORTED_CAPABILITY", "Lip Sync duration and frame limit must be positive.")
        # Magic Hour's published Lite rate is one credit per output frame. The
        # configured value only overrides that rate for account-specific terms.
        rate = self.settings.magic_hour_lip_sync_credits_per_frame or 1.0
        return math.ceil(duration * max_fps * rate)

    def submit_lip_sync(self, video: Path, audio: Path, duration: float,
                        idempotency_key: str, max_fps: int = 12) -> str:
        if not idempotency_key:
            raise AppError("VALIDATION_ERROR", "A stable idempotency key is required for Lip Sync.")
        if duration <= 0 or duration > 300 or max_fps < 1:
            raise AppError("UNSUPPORTED_CAPABILITY", "Lip Sync duration or frame limit is unsupported.")
        video_path, audio_path = self._upload_video_audio(video, audio)
        data = self.http.json(
            "POST", "/v1/lip-sync", idempotent=True,
            headers={"Idempotency-Key": idempotency_key},
            json={"start_seconds": 0, "end_seconds": round(duration, 3),
                  "max_fps_limit": max_fps,
                  "assets": {"audio_file_path": audio_path, "video_source": "file",
                             "video_file_path": video_path},
                  "style": {"generation_mode": "lite"}})
        return str(require(data, "id"))

    def submit(self, request: AvatarRequest) -> str:
        if request.audio_duration > 300:
            raise AppError("UNSUPPORTED_CAPABILITY", "Audio is longer than 300 seconds.")
        image_path, audio_path = self._upload(request.image, request.audio)
        # Idempotency-Key: a resend within 24h returns the original project, so retrying is safe.
        data = self.http.json(
            "POST", "/v1/ai-talking-photo", idempotent=True,
            headers={"Idempotency-Key": request.idempotency_key},
            json={"start_seconds": 0, "end_seconds": round(request.audio_duration, 2),
                  "assets": {"image_file_path": image_path, "audio_file_path": audio_path},
                  "style": {"generation_mode": "realistic"},
                  "resolution": "480p"})
        return str(require(data, "id"))

    def poll(self, task_id: str) -> TaskStatus:
        if not task_id.replace("-", "").replace("_", "").isalnum():
            return TaskStatus("failed", error="Invalid task id.")
        data = self.http.json("GET", f"/v1/video-projects/{task_id}")
        status = require(data, "status")
        credits = data.get("credits_charged")
        if (credits is not None and
                (isinstance(credits, bool) or not isinstance(credits, (int, float))
                 or not math.isfinite(credits) or credits < 0)):
            raise AppError("PROVIDER_BAD_RESPONSE", "Magic Hour returned invalid charged credits.")
        if status == "complete":
            return TaskStatus("succeeded", result_url=require(data, "downloads", 0, "url"),
                              credits_charged=credits)
        if status in ("error", "canceled"):
            error = data.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            safe_code = (isinstance(code, str) and code.isascii()
                         and code.replace("_", "").replace("-", "").isalnum())
            detail = f" ({code})" if safe_code else ""
            return TaskStatus("failed", error=f"Magic Hour project {status}{detail}.",
                              credits_charged=credits)
        if status in ("queued", "rendering"):
            return TaskStatus("pending")
        raise AppError("PROVIDER_BAD_RESPONSE", "Magic Hour returned an unsupported project status.")
