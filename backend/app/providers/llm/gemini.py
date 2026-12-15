"""Gemini generateContent over REST with JSON output, validated by Pydantic."""
from __future__ import annotations

import json

from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import Capabilities, LLMProvider, ProviderInfo
from app.providers.http import ProviderHTTP, require
from app.providers.llm import prompts
from app.schemas.storyboard import Storyboard, StoryboardScene


class GeminiLLM(LLMProvider):
    def __init__(self, settings: Settings, transport=None):
        self.info = ProviderInfo(
            "gemini", "llm", settings.gemini_model, settings.gemini_billing,
            Capabilities(("storyboard", "rewrite_scene"), notes="Free-tier input may be used by Google."),
            settings.missing_for("gemini"))
        self.http = ProviderHTTP("gemini", settings.gemini_base_url,
                                 {"x-goog-api-key": settings.gemini_api_key.get_secret_value()},
                                 settings.provider_timeout_seconds, settings.max_provider_retries, transport)

    def _generate(self, prompt: str) -> dict:
        data = self.http.json(
            "POST", f"/models/{self.info.model}:generateContent", idempotent=True,
            json={"systemInstruction": {"parts": [{"text": prompts.SYSTEM}]},
                  "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}})
        parts = require(data, "candidates", 0, "content", "parts")
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise AppError("PROVIDER_BAD_RESPONSE", "The model did not return valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise AppError("PROVIDER_BAD_RESPONSE", "The model did not return a JSON object.")
        return parsed

    def generate_storyboard(self, brief: dict) -> Storyboard:
        try:
            return Storyboard.model_validate(self._generate(prompts.storyboard_prompt(brief)))
        except ValidationError as exc:
            fields = [".".join(map(str, e["loc"])) for e in exc.errors()][:8]
            raise AppError("PROVIDER_BAD_RESPONSE", "The storyboard failed validation.",
                           details={"fields": fields}) from exc

    def rewrite_scene(self, scene: StoryboardScene, instruction: str) -> str:
        value = require(self._generate(prompts.rewrite_prompt(scene, instruction)), "visual_prompt")
        if not isinstance(value, str) or not 3 <= len(value) <= 2000:
            raise AppError("PROVIDER_BAD_RESPONSE")
        return value

    def check_connection(self) -> str:
        self.http.request("GET", f"/models/{self.info.model}")
        return "The API key and model were accepted."
