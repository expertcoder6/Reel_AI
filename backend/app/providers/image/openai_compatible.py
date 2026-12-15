"""Image generation for Agnes and BytePlus (Seedream) via an images/generations endpoint.

The paths come from provider docs; the request and response shape is ASSUMED to follow
the OpenAI images API and has not been verified for either provider.
"""
from __future__ import annotations

import base64
from pathlib import Path

from app.core.config import Settings
from app.media.composer import target_size
from app.providers.base import Capabilities, ImageProvider, ProviderInfo
from app.providers.http import ProviderHTTP, download, require


class OpenAIStyleImage(ImageProvider):
    def __init__(self, settings: Settings, vendor: str, transport=None):
        base, path, key, model, billing = {
            "agnes": (settings.agnes_base_url, "/v1/images/generations", settings.agnes_api_key,
                      settings.agnes_image_model, settings.agnes_billing),
            "byteplus": (settings.byteplus_base_url, "/images/generations", settings.byteplus_api_key,
                         settings.byteplus_image_model, settings.byteplus_billing),
        }[vendor]
        self.path, self.max_bytes = path, 25 * 1024 * 1024
        self.info = ProviderInfo(vendor, "image", model, billing,
                                 Capabilities(("text_to_image",), notes="Response shape unverified."),
                                 settings.missing_for(f"{vendor}_image"))
        self.http = ProviderHTTP(vendor, base, {"Authorization": f"Bearer {key.get_secret_value()}"},
                                 settings.provider_timeout_seconds, settings.max_provider_retries, transport)

    def generate_image(self, prompt: str, aspect_ratio: str, out: Path) -> None:
        w, h = target_size(aspect_ratio, "1080p" if self.info.name == "byteplus" else "720p")
        data = self.http.json("POST", self.path,
                              json={"model": self.info.model, "prompt": prompt, "size": f"{w}x{h}"})
        item = require(data, "data", 0)
        if item.get("b64_json"):
            out.write_bytes(base64.b64decode(item["b64_json"]))
        else:
            download(require(item, "url"), out, self.max_bytes)
