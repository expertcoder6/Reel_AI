"""BytePlus ModelArk Seedance tasks. Docs checked 2026-12-04."""
from __future__ import annotations

import base64
import math
import mimetypes

from app.core.config import Settings
from app.providers.base import Capabilities, ProviderInfo, TaskStatus, VideoProvider, VideoRequest
from app.providers.http import ProviderHTTP, require


class BytePlusVideo(VideoProvider):
    def __init__(self, settings: Settings, transport=None):
        self.min, self.max = settings.byteplus_min_duration, settings.byteplus_max_duration
        resolutions = tuple(r.strip() for r in settings.byteplus_resolutions.split(",") if r.strip())
        self.info = ProviderInfo(
            "byteplus", "video", settings.byteplus_video_model, settings.byteplus_billing,
            Capabilities(("text_to_video",), resolutions=resolutions,
                         min_duration=self.min, max_duration=self.max,
                         notes="First-frame image payload is pending real-provider verification and is disabled."),
            settings.missing_for("byteplus_video"), settings.byteplus_cost_per_second)
        self.http = ProviderHTTP("byteplus", settings.byteplus_base_url,
                                 {"Authorization": f"Bearer {settings.byteplus_api_key.get_secret_value()}"},
                                 settings.provider_timeout_seconds, settings.max_provider_retries, transport)

    def submit(self, request: VideoRequest) -> str:
        content: list[dict] = [{"type": "text", "text": request.prompt}]
        if request.reference_images:
            image = request.reference_images[0]
            mime = mimetypes.guess_type(image.name)[0] or "image/png"
            encoded = base64.b64encode(image.read_bytes()).decode()
            content.append({"type": "image_url", "role": "first_frame",
                            "image_url": {"url": f"data:{mime};base64,{encoded}"}})
        data = self.http.json("POST", "/contents/generations/tasks", json={
            "model": self.info.model, "content": content, "ratio": request.aspect_ratio,
            "resolution": request.resolution, "generate_audio": False,
            "duration": min(self.max, max(self.min, math.ceil(request.duration)))})
        return str(require(data, "id"))

    def poll(self, task_id: str) -> TaskStatus:
        if not task_id.replace("-", "").replace("_", "").isalnum():
            return TaskStatus("failed", error="Invalid task id.")
        data = self.http.json("GET", f"/contents/generations/tasks/{task_id}")
        status = require(data, "status")
        if status == "succeeded":
            return TaskStatus("succeeded", result_url=require(data, "content", "video_url"))
        if status in ("failed", "expired", "cancelled"):
            return TaskStatus("failed", error=f"BytePlus task {status}.")
        return TaskStatus("pending")
