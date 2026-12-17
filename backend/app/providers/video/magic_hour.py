"""Magic Hour text-to-video using the Free-plan LTX 2.5 / 480p configuration."""
from __future__ import annotations

import math

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import Capabilities, ProviderInfo, TaskStatus, VideoProvider, VideoRequest
from app.providers.http import ProviderHTTP, require

MODEL = "ltx-2.5"
RESOLUTION = "480p"


class MagicHourVideo(VideoProvider):
    def __init__(self, settings: Settings, transport=None):
        self.info = ProviderInfo(
            "magic_hour", "video", MODEL, settings.magic_hour_billing,
            Capabilities(("text_to_video",), resolutions=(RESOLUTION,), min_duration=1, max_duration=60,
                         notes="LTX 2.5 text-to-video, explicitly constrained to 480p."),
            settings.missing_for("magic_hour"))
        self.http = ProviderHTTP("magic_hour", settings.magic_hour_base_url,
                                 {"Authorization": f"Bearer {settings.magic_hour_api_key.get_secret_value()}"},
                                 settings.provider_http_timeout, settings.max_provider_retries, transport)

    @staticmethod
    def _duration(request: VideoRequest) -> int:
        duration = math.ceil(request.duration)
        if not 1 <= duration <= 60:
            raise AppError("UNSUPPORTED_CAPABILITY", "Magic Hour LTX 2.5 supports 1–60 second clips.")
        return duration

    def estimate_credits(self, request: VideoRequest) -> int:
        duration = self._duration(request)
        data = self.http.json(
            "GET", "/v1/estimate/video",
            params={"tool": "text-to-video", "model": MODEL, "resolution": RESOLUTION,
                    "end_seconds": duration, "audio": str(request.generate_audio).lower()})
        credits = require(data, "estimated_credits")
        if isinstance(credits, bool) or not isinstance(credits, int) or credits < 0:
            raise AppError("PROVIDER_BAD_RESPONSE", "Magic Hour returned an invalid credit estimate.")
        return credits

    def submit(self, request: VideoRequest) -> str:
        duration = self._duration(request)
        if not request.idempotency_key:
            raise AppError("VALIDATION_ERROR", "A stable idempotency key is required for Magic Hour video.")
        data = self.http.json(
            "POST", "/v1/text-to-video", idempotent=False,
            headers={"Idempotency-Key": request.idempotency_key},
            json={"model": MODEL, "resolution": RESOLUTION, "end_seconds": duration,
                  "aspect_ratio": request.aspect_ratio, "audio": request.generate_audio,
                  "style": {"prompt": request.prompt}})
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
