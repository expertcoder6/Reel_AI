"""Gemini generateContent over REST with JSON output, validated by Pydantic."""
from __future__ import annotations

import contextvars
import json
import math
from copy import deepcopy
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.base import Capabilities, LLMProvider, ProviderInfo
from app.providers.http import ProviderHTTP, require
from app.providers.llm import prompts
from app.schemas.storyboard import Storyboard, StoryboardScene


class GeminiLLM(LLMProvider):
    # A scene every ~6 seconds keeps long jobs cinematic without asking the model
    # for an unnecessarily large 20-scene JSON response. These bounds limit
    # planning work only; the approved scene durations still sum to the full video.
    TARGET_SCENE_SECONDS = 6
    MIN_OUTPUT_TOKENS = 2048
    TOKENS_PER_SCENE = 512
    OUTPUT_TOKEN_CEILING = 8192

    def __init__(self, settings: Settings, transport=None):
        self.info = ProviderInfo(
            "gemini", "llm", settings.gemini_model, settings.gemini_billing,
            Capabilities(("storyboard", "rewrite_scene"), notes="Free-tier input may be used by Google."),
            settings.missing_for("gemini"))
        self.http = ProviderHTTP("gemini", settings.gemini_base_url,
                                 {"x-goog-api-key": settings.gemini_api_key.get_secret_value()},
                                 settings.provider_http_timeout, settings.max_provider_retries, transport)
        self._response_diagnostics: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
            f"gemini_response_diagnostics_{id(self)}", default=None)

    def consume_response_diagnostics(self) -> dict[str, Any] | None:
        diagnostics = self._response_diagnostics.get()
        self._response_diagnostics.set(None)
        return diagnostics

    @staticmethod
    def _response_schema(schema: dict) -> dict:
        """Drop annotation/length keywords outside Gemini's supported JSON Schema subset."""
        schema = deepcopy(schema)
        unsupported = {"default", "minLength", "maxLength", "exclusiveMinimum", "exclusiveMaximum",
                       "pattern", "uniqueItems", "multipleOf"}
        def clean(value):
            if not isinstance(value, dict):
                return value
            result = {}
            for key, child in value.items():
                if key in unsupported:
                    continue
                # `title` is a schema annotation, but it is also a real Storyboard
                # property name. Recurse by schema position, never by key spelling.
                if key in ("properties", "$defs") and isinstance(child, dict):
                    result[key] = {name: clean(subschema) for name, subschema in child.items()}
                elif key in ("items", "additionalProperties") and isinstance(child, dict):
                    result[key] = clean(child)
                elif key in ("anyOf", "oneOf", "allOf", "prefixItems") and isinstance(child, list):
                    result[key] = [clean(subschema) for subschema in child]
                else:
                    result[key] = child
            return result

        result = clean(schema)
        GeminiLLM._validate_response_schema(result)
        return result

    @staticmethod
    def _validate_response_schema(schema: dict) -> None:
        """Fail locally if a schema object requires a property it does not define."""
        def visit(value, path: str) -> None:
            if not isinstance(value, dict):
                return
            properties = value.get("properties")
            required = value.get("required", [])
            if required and not isinstance(properties, dict):
                raise AppError("INTERNAL_ERROR", "Gemini response schema is invalid.", retryable=False,
                               details={"schema_path": path, "reason": "required_without_properties"})
            if isinstance(properties, dict):
                missing = [name for name in required if name not in properties]
                if missing:
                    raise AppError("INTERNAL_ERROR", "Gemini response schema is invalid.", retryable=False,
                                   details={"schema_path": path, "missing_properties": missing})
                for name, child in properties.items():
                    visit(child, f"{path}.properties.{name}")
            for name, child in (value.get("$defs") or {}).items():
                visit(child, f"{path}.$defs.{name}")
            for name in ("items", "additionalProperties"):
                visit(value.get(name), f"{path}.{name}")
            for name in ("anyOf", "oneOf", "allOf", "prefixItems"):
                for index, child in enumerate(value.get(name, []) if isinstance(value.get(name), list) else []):
                    visit(child, f"{path}.{name}.{index}")

        visit(schema, "$")

    @staticmethod
    def _bad_response(reason: str, diagnostics: dict, message: str) -> AppError:
        return AppError("PROVIDER_BAD_RESPONSE", message,
                        details={"gemini_diagnostics": {**diagnostics, "reason": reason}})

    @classmethod
    def planning_profile(cls, brief: dict) -> dict:
        """Bound structured output from duration and provider scene constraints."""
        try:
            target = float(brief["target_duration_seconds"])
            max_scene = float(brief["max_scene_duration_seconds"])
            max_scenes = int(brief["max_scenes"])
            min_scene = float(brief.get("min_scene_duration_seconds", 0) or 0)
        except (KeyError, TypeError, ValueError) as exc:
            raise AppError("VALIDATION_ERROR", "Gemini planning limits are incomplete.") from exc
        if (not math.isfinite(target) or not math.isfinite(max_scene) or not math.isfinite(min_scene)
                or target <= 0 or max_scene <= 0 or min_scene < 0):
            raise AppError("VALIDATION_ERROR", "Gemini planning durations must be positive and finite.")
        minimum_scenes = math.ceil(target / max_scene)
        preferred_scenes = max(minimum_scenes, math.ceil(target / cls.TARGET_SCENE_SECONDS))
        max_feasible_scenes = math.floor(target / min_scene) if min_scene > 0 else max_scenes
        scene_count = min(preferred_scenes, max_scenes, max_feasible_scenes)
        if scene_count < minimum_scenes:
            raise AppError("UNSUPPORTED_CAPABILITY",
                           "The scene limit cannot cover the requested duration within provider limits.",
                           details={"minimum_scenes_required": minimum_scenes,
                                    "maximum_scenes_allowed": min(max_scenes, max_feasible_scenes)})
        max_output_tokens = min(
            cls.OUTPUT_TOKEN_CEILING,
            max(cls.MIN_OUTPUT_TOKENS, 1024 + scene_count * cls.TOKENS_PER_SCENE),
        )
        return {"preferred_scene_count": scene_count,
                "max_output_tokens": max_output_tokens,
                "target_duration_seconds": target}

    def _generate(self, prompt: str, schema: dict, *, max_output_tokens: int | None = None
                  ) -> tuple[dict[str, Any], dict[str, Any]]:
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "responseJsonSchema": self._response_schema(schema),
        }
        if max_output_tokens is not None:
            generation_config["maxOutputTokens"] = max_output_tokens
        # Gemini 3+ supports explicit thinking levels. LOW is appropriate for
        # constrained creative planning and avoids spending default reasoning
        # budget on a schema-heavy response. Older configured models omit it.
        model = self.info.model.lower()
        if model.startswith(("gemini-3.", "gemini-4.")):
            generation_config["thinkingConfig"] = {"thinkingLevel": "LOW"}
        data = self.http.json(
            "POST", f"/models/{self.info.model}:generateContent", idempotent=True,
            retry_read_timeout=False, retry_write_timeout=False,
            json={"systemInstruction": {"parts": [{"text": prompts.SYSTEM}]},
                  "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                  "generationConfig": generation_config})
        prompt_feedback = data.get("promptFeedback")
        prompt_feedback = prompt_feedback if isinstance(prompt_feedback, dict) else {}
        usage = data.get("usageMetadata")
        usage = usage if isinstance(usage, dict) else {}
        candidates = data.get("candidates")
        diagnostics = {
            "candidate_count": len(candidates) if isinstance(candidates, list) else 0,
            "prompt_block_reason": prompt_feedback.get("blockReason"),
            "response_id": data.get("responseId"),
            "model_version": data.get("modelVersion"),
            "usage": {key: usage.get(key) for key in
                      ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount",
                       "totalTokenCount")},
        }
        if diagnostics["prompt_block_reason"]:
            raise self._bad_response("safety_blocked", diagnostics,
                                     "Gemini blocked the prompt; revise the brief before retrying.")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            raise self._bad_response("missing_candidate", diagnostics,
                                     "Gemini returned no usable candidate.")
        candidate = candidates[0]
        diagnostics["finish_reason"] = candidate.get("finishReason")
        ratings = candidate.get("safetyRatings")
        diagnostics["safety_ratings"] = [
            {key: rating.get(key) for key in ("category", "probability", "blocked")}
            for rating in (ratings if isinstance(ratings, list) else []) if isinstance(rating, dict)
        ][:16]
        finish_reason = candidate.get("finishReason")
        if not isinstance(finish_reason, str):
            finish_reason = None
        if finish_reason in {"MAX_TOKENS", "CONTINUATION"}:
            raise self._bad_response("output_truncated", diagnostics,
                                     "Gemini stopped before completing the storyboard.")
        if finish_reason in {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}:
            raise self._bad_response("safety_blocked", diagnostics,
                                     "Gemini blocked the generated response.")
        if finish_reason and finish_reason != "STOP":
            raise self._bad_response("unfinished_candidate", diagnostics,
                                     "Gemini did not finish a complete response.")
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise self._bad_response("missing_content", diagnostics,
                                     "Gemini returned no response content.")
        text_parts = [p.get("text", "") for p in parts
                      if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str)]
        text = "".join(text_parts)
        diagnostics.update(part_count=len(parts), text_chars=len(text),
                           thought_part_count=sum(bool(p.get("thought")) for p in parts if isinstance(p, dict)))
        if not text.strip():
            raise self._bad_response("empty_content", diagnostics,
                                     "Gemini returned an empty response.")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            diagnostics["json_error"] = {"line": exc.lineno, "column": exc.colno, "position": exc.pos}
            raise self._bad_response("invalid_json", diagnostics,
                                     "Gemini returned malformed JSON.") from exc
        if not isinstance(parsed, dict):
            raise self._bad_response("wrong_json_root", diagnostics,
                                     "Gemini returned JSON that was not an object.")
        return parsed, diagnostics

    @staticmethod
    def _storyboard_response_schema() -> dict:
        schema = Storyboard.model_json_schema()
        scene_schema = schema.get("$defs", {}).get("StoryboardScene", {})
        properties = scene_schema.get("properties", {})
        # Scene IDs are generated and validated locally; the LLM owns scene
        # ordering and content, not persistent database identifiers.
        properties.pop("scene_id", None)
        scene_schema["required"] = [name for name in scene_schema.get("required", [])
                                    if name != "scene_id"]
        return schema

    def generate_storyboard(self, brief: dict) -> Storyboard:
        self._response_diagnostics.set(None)
        response_diagnostics: dict[str, Any] = {}
        try:
            profile = self.planning_profile(brief)
            planned_brief = {**brief, **profile}
            response_schema = self._storyboard_response_schema()
            value, response_diagnostics = self._generate(
                prompts.storyboard_prompt(planned_brief), response_schema,
                max_output_tokens=profile["max_output_tokens"])
            self._response_diagnostics.set(response_diagnostics)
            for scene in value.get("scenes", []):
                if isinstance(scene, dict):
                    scene.pop("scene_id", None)
            if len(value.get("scenes", [])) != profile["preferred_scene_count"]:
                raise self._bad_response(
                    "scene_count_mismatch",
                    {**response_diagnostics,
                     "expected_scene_count": profile["preferred_scene_count"],
                     "actual_scene_count": len(value.get("scenes", []))
                     if isinstance(value.get("scenes"), list) else None},
                    "Gemini returned a storyboard with an unexpected scene count.")
            return Storyboard.model_validate(value)
        except AppError:
            raise
        except ValidationError as exc:
            issues = [{"field": ".".join(map(str, e["loc"])) or "$",
                       "type": e["type"], "message": e["msg"]} for e in exc.errors()[:8]]
            fields = [issue["field"] for issue in issues]
            raise AppError("PROVIDER_BAD_RESPONSE", "The storyboard failed validation.",
                           details={"fields": fields, "validation_issues": issues,
                                    "gemini_diagnostics": response_diagnostics}) from exc

    def storyboard_request_profile(self, brief: dict) -> dict:
        """Return safe, non-content request sizing data for persisted diagnostics."""
        profile = self.planning_profile(brief)
        prompt = prompts.storyboard_prompt({**brief, **profile})
        schema = self._response_schema(self._storyboard_response_schema())
        return {"target_duration_seconds": profile["target_duration_seconds"],
                "planned_scene_count": profile["preferred_scene_count"],
                "max_output_tokens": profile["max_output_tokens"],
                "prompt_chars": len(prompt),
                "response_schema_chars": len(json.dumps(schema, separators=(",", ":")))}

    def rewrite_scene(self, scene: StoryboardScene, instruction: str) -> str:
        self._response_diagnostics.set(None)
        schema = {"type": "object", "properties": {"visual_prompt": {"type": "string"}},
                  "required": ["visual_prompt"]}
        result, _diagnostics = self._generate(prompts.rewrite_prompt(scene, instruction), schema)
        self._response_diagnostics.set(_diagnostics)
        value = require(result, "visual_prompt")
        if not isinstance(value, str) or not 3 <= len(value) <= 2000:
            raise AppError("PROVIDER_BAD_RESPONSE")
        return value

    def check_connection(self) -> str:
        self.http.request("GET", f"/models/{self.info.model}")
        return "The API key and model were accepted."
