"""Agnes Video 2.5 Flash. Docs checked 2026-12-09 (see docs/PROVIDER_SETUP.md).

Supports agnes-video-2.5-flash text-to-video and polls /agnesapi with video_id.
Text-to-video only: image inputs must be public URLs, which local storage cannot provide.
"""
from __future__ import annotations

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import redact
from app.providers.base import Capabilities, ProviderInfo, TaskStatus, VideoProvider, VideoRequest
from app.providers.http import ProviderHTTP, require

SUPPORTED_MODELS = ("agnes-video-2.5-flash",)


class AgnesVideo(VideoProvider):
    def __init__(self, settings: Settings, transport=None):
        model = settings.agnes_video_model
        missing = settings.missing_for("agnes_video")
        if model and model not in SUPPORTED_MODELS:
            missing.append(f"AGNES_VIDEO_MODEL must be one of {', '.join(SUPPORTED_MODELS)}")
        self.info = ProviderInfo(
            "agnes", "video", model, settings.agnes_billing,
            Capabilities(("text_to_video",), aspect_ratios=("21:9", "16:9", "4:3", "1:1", "3:4", "9:16"),
                         resolutions=("720p",), min_duration=4, max_duration=12,
                         notes="Text-to-video only in this adapter."),
            missing, settings.agnes_cost_per_second)
        base_url = settings.agnes_base_url.rstrip("/")
        if base_url.endswith("/v1"):
            base_url = base_url[:-3]
        self.http = ProviderHTTP("agnes", base_url,
                                 {"Authorization": f"Bearer {settings.agnes_api_key.get_secret_value()}"},
                                 settings.provider_timeout_seconds, settings.max_provider_retries, transport)

    def submit(self, request: VideoRequest) -> str:
        if request.resolution != "720p":
            raise AppError("UNSUPPORTED_CAPABILITY", "Agnes video supports 720p only.")
        duration = float(request.duration)
        if not 4 <= duration <= 12:
            raise AppError("UNSUPPORTED_CAPABILITY", "Agnes video durations must be between 4 and 12 seconds.")
        if not duration.is_integer():
            raise AppError("UNSUPPORTED_CAPABILITY", "Agnes video durations must be whole seconds.")
        data = self.http.json("POST", "/v1/videos", json={
            "model": self.info.model, "prompt": request.prompt, "mode": "text",
            "seconds": str(int(duration)), "size": "720P", "aspect_ratio": request.aspect_ratio},
            retry_limit=0 if self.info.billing == "trial" else None)
        return str(require(data, "video_id"))

    def poll(self, task_id: str) -> TaskStatus:
        data = self.http.json("GET", "/agnesapi",
                              params={"video_id": task_id, "model_name": self.info.model})
        status = require(data, "status")
        if status == "completed":
            return TaskStatus("succeeded", result_url=require(data, "url"))
        if status == "failed":
            error = data.get("error")
            message = error.get("message") if isinstance(error, dict) else error
            safe_message = redact(message.strip())[:500] if isinstance(message, str) and message.strip() else None
            return TaskStatus("failed", error=safe_message or "Agnes reported a failed generation.")
        return TaskStatus("pending")
