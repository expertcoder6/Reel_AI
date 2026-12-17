"""One method per workflow stage. Every stage is idempotent: finished work is skipped.

run_stage() returns None to continue/stop according to job status, or a delay in seconds
when it is waiting for a provider.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, timedelta
from functools import partial
from pathlib import Path

from app.container import Context
from app.core.exceptions import QUOTA_CODES, AppError
from app.media.composer import CompositionOptions, SceneInput, clean_workdir, target_size
from app.providers.base import AvatarRequest, Provider, VideoRequest
from app.providers.http import observe_http_attempts
from app.schemas.records import (
    Asset,
    Job,
    Project,
    ProviderCall,
    ProviderUsage,
    Scene,
    StoryboardRecord,
    utcnow,
)
from app.schemas.states import STOPPED
from app.schemas.states import JobStatus as S
from app.schemas.storyboard import Storyboard
from app.services import project_service, quota_service
from app.services.asset_service import add_asset
from app.services.job_service import JobInterrupted, note, transition

LEASE_SECONDS = 1800
log = logging.getLogger(__name__)

QUEUES = {S.QUEUED: "script", S.SCRIPT_GENERATING: "script", S.REFERENCE_GENERATING: "image",
          S.SCENE_GENERATING: "video", S.VOICE_GENERATING: "voice", S.LIP_SYNC_GENERATING: "video",
          S.ASSET_VALIDATING: "media", S.COMPOSING: "media", S.FINAL_VALIDATING: "media"}


class Pipeline:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.handlers = {
            S.QUEUED: self.input_node,
            S.SCRIPT_GENERATING: self.script_node,
            S.REFERENCE_GENERATING: self.reference_node,
            S.SCENE_GENERATING: self.video_node,
            S.VOICE_GENERATING: self.voice_node,
            S.LIP_SYNC_GENERATING: self.presenter_node,
            S.ASSET_VALIDATING: self.validation_node,
            S.COMPOSING: self.composition_node,
            S.FINAL_VALIDATING: self.final_validation_node,
        }

    # ---- driver -----------------------------------------------------------

    @contextmanager
    def lock(self, job_id: str):
        got = self.ctx.repo.acquire_lock(job_id, LEASE_SECONDS)
        try:
            yield got
        finally:
            if got:
                self.ctx.repo.release_lock(job_id)

    def run_stage(self, job_id: str) -> float | None:
        job = self.ctx.repo.get(Job, job_id)
        handler = self.handlers.get(S(job.status))
        if handler is None:
            return None
        try:
            return handler(job)
        except JobInterrupted:
            return None
        except AppError as exc:
            self._stop(job_id, exc)
        except Exception as exc:  # keep the job recoverable; never leak the raw message
            log.exception("Unhandled pipeline stage error", extra={"job_id": job_id, "stage": job.status})
            self._stop(job_id, AppError("INTERNAL_ERROR", details={"type": type(exc).__name__}))
        return None

    def drive(self, job_id: str, max_steps: int = 200, sleep=time.sleep) -> Job:
        """Run synchronously until the job stops. Used by tests and the local demo."""
        with self.lock(job_id) as got:
            if not got:
                raise AppError("CONFLICT", "The job is locked by another worker.")
            for _ in range(max_steps):
                if S(self.ctx.repo.get(Job, job_id).status) in (*STOPPED, S.DRAFT):
                    break
                delay = self.run_stage(job_id)
                if delay:
                    sleep(delay)
        return self.ctx.repo.get(Job, job_id)

    def _stop(self, job_id: str, error: AppError) -> None:
        if error.code in QUOTA_CODES:
            target = S.PAUSED_QUOTA
        elif error.code in ("PAID_APPROVAL_REQUIRED", "TRIAL_APPROVAL_REQUIRED",
                            "GENERATION_APPROVAL_REQUIRED"):
            target = S.AWAITING_USER_APPROVAL
        else:
            target = S.FAILED
        message = {
            "PAID_APPROVAL_REQUIRED": "Awaiting paid approval",
            "TRIAL_APPROVAL_REQUIRED": "Awaiting trial approval",
            "GENERATION_APPROVAL_REQUIRED": "Awaiting generation approval",
        }.get(error.code, "Paused: provider quota or credits" if target == S.PAUSED_QUOTA
              else "Generation failed")
        try:
            transition(self.ctx, job_id, target, message, error=error)
        except (AppError, JobInterrupted):
            pass  # already cancelled or stopped

    def _alive(self, job: Job) -> None:
        """Renew the lease and stop if the user cancelled."""
        current = self.ctx.repo.get(Job, job.id)
        if current.status != job.status:
            raise JobInterrupted(job.id)
        if current.locked_until:  # renew only a lease that a worker actually holds
            self.ctx.repo.update(Job, job.id, locked_until=utcnow() + timedelta(seconds=LEASE_SECONDS))

    # ---- helpers ----------------------------------------------------------

    def _call(self, job: Job, provider: Provider, operation: str, fn, *, scene: Scene | None = None,
              seconds: float = 0, count_call: bool = True, require_paid_approval: bool = True,
              request_profile: dict | None = None):
        quota_service.authorize(self.ctx, job, provider, count_call=count_call,
                                require_paid_approval=require_paid_approval)
        started, status, code = time.monotonic(), "succeeded", None
        http_attempts = []
        request_metadata = dict(request_profile or {})
        response_metadata = {}

        def record_attempt(event: dict) -> None:
            if provider.info.name != "gemini":
                return
            http_attempts.append(event)
            request_metadata.update(
                correlation_id=event["correlation_id"], method=event["method"], path=event["path"])
            response_metadata.update(
                attempt_diagnostics=http_attempts,
                http_status=event.get("http_status"),
                response_metadata=event.get("response_metadata", {}),
                total_duration_ms=event["total_duration_ms"])
            if event["retry_status"] != "retrying":
                return
            if event.get("timeout_type"):
                failure = event["timeout_type"]
            elif event.get("http_status") is not None:
                failure = f"HTTP {event['http_status']}"
            else:
                failure = event["error_code"]
            detail = f": {event['provider_message']}" if event.get("provider_message") else ""
            note(self.ctx, job.id,
                 f"{provider.info.name} {operation} attempt {event['attempt']} "
                 f"({failure}, {event['duration_ms']} ms){detail}; retrying in "
                 f"{event['retry_delay_seconds']}s; correlation_id={event['correlation_id']}",
                 event_metadata={"retry_status": "retrying", "http_attempt": event})

        try:
            with observe_http_attempts(record_attempt):
                result = fn()
            if provider.info.name == "gemini" and hasattr(provider, "consume_response_diagnostics"):
                diagnostics = provider.consume_response_diagnostics()
                if diagnostics:
                    response_metadata["gemini_diagnostics"] = diagnostics
            retries = [event for event in http_attempts if event["retry_status"] == "retrying"]
            if retries:
                note(self.ctx, job.id,
                     f"{provider.info.name} {operation} recovered after {len(retries)} retry "
                     f"{'attempt' if len(retries) == 1 else 'attempts'}; "
                     f"correlation_id={http_attempts[-1]['correlation_id']}",
                     event_metadata={"retry_status": "recovered",
                                     "retry_attempts": len(retries),
                                     "attempt_diagnostics": http_attempts})
            return result
        except AppError as exc:
            status, code = "failed", exc.code
            if provider.info.name == "gemini" and exc.details.get("gemini_diagnostics"):
                response_metadata["gemini_diagnostics"] = exc.details["gemini_diagnostics"]
            quota_service.record_failure(self.ctx, provider.info.name, exc)
            raise
        except BaseException:
            status, code = "failed", "INTERNAL_ERROR"
            raise
        finally:
            self.ctx.repo.add(ProviderCall(
                job_id=job.id, scene_id=scene.id if scene else None, provider=provider.info.name,
                operation=operation, model=("lip-sync-lite" if operation == "lip_sync"
                                            else provider.info.model), status=status, error_code=code,
                duration_ms=int((time.monotonic() - started) * 1000),
                request_metadata=request_metadata, response_metadata=response_metadata,
                estimated_cost=quota_service.estimate_cost(provider, seconds)))

    @staticmethod
    def _fingerprint(*values) -> str:
        payload = json.dumps(values, sort_keys=True, default=str, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()

    @staticmethod
    def _operation_attempt(scene: Scene, operation: str) -> int:
        if operation == "speech":
            # Dialogue audio is regenerated with a new scene generation. Keep the
            # same identity when resuming this attempt, and assign a fresh identity
            # after the scene has been reset for another generation.
            return max(1, scene.attempts if scene.provider_task_id else scene.attempts + 1)
        if operation == "lip_sync":
            # Lip Sync output belongs to the corresponding video attempt. Before a
            # regenerated video is submitted, plan its next attempt; after submit,
            # keep using that same attempt while resuming the task.
            return scene.attempts if scene.provider_task_id else scene.attempts + 1
        if operation in ("video", "talking_photo"):
            return scene.attempts if scene.submit_state == "submitting" else scene.attempts + 1
        return 1

    def _generation_entry(self, provider: Provider, operation: str, scene: Scene, *,
                          duration_seconds: float | None = None, resolution: str | None = None,
                          input_characters: int | None = None, request_fingerprint: str = "",
                          estimated_credits: int | float | None = None) -> dict:
        attempt = self._operation_attempt(scene, operation)
        return {
            "operation_id": f"{provider.info.name}:{operation}:{scene.id}:{attempt}",
            "provider": provider.info.name,
            "model": ("lip-sync-lite" if operation == "lip_sync"
                      else provider.info.model or "unspecified"),
            "billing": provider.info.billing,
            "operation": operation,
            "scene_id": scene.id,
            "scene_number": scene.scene_number,
            "attempt": attempt,
            "duration_seconds": duration_seconds,
            "resolution": resolution,
            "input_characters": input_characters,
            "request_fingerprint": request_fingerprint,
            "estimated_credits": estimated_credits,
        }

    @staticmethod
    def _approved_operations(job: Job) -> list[dict]:
        approval = job.progress_metadata.get("generation_approval")
        operations = approval.get("operations", []) if isinstance(approval, dict) else []
        return [entry for entry in operations if isinstance(entry, dict)]

    @staticmethod
    def _matches_operation(approved: dict, expected: dict) -> bool:
        fields = ("operation_id", "provider", "model", "operation", "scene_id", "attempt",
                  "request_fingerprint")
        if any(approved.get(field) != expected.get(field) for field in fields):
            return False
        return all(approved.get(field) is None or approved.get(field) == expected.get(field)
                   for field in ("duration_seconds", "resolution", "input_characters"))

    def _pending_generation(self, job: Job, project: Project, scenes: list[Scene],
                            new_operations: list[dict]) -> dict:
        operations = {entry["operation_id"]: entry for entry in self._approved_operations(job)}
        operations.update({entry["operation_id"]: entry for entry in new_operations})
        planned = list(operations.values())
        credits = [entry["estimated_credits"] for entry in planned
                   if isinstance(entry.get("estimated_credits"), int | float)]
        unknown = [entry for entry in planned if entry.get("estimated_credits") is None]
        known_subtotal = sum(credits) if credits else None
        providers = []
        for entry in planned:
            provider_model = {"provider": entry["provider"], "model": entry["model"]}
            if provider_model not in providers:
                providers.append(provider_model)
        return {
            "key": uuid.uuid4().hex,
            "scope": "job",
            "operations": planned,
            "new_operations": new_operations,
            "provider_models": providers,
            "total_duration_seconds": sum(scene.duration for scene in scenes),
            "resolution": project.resolution,
            "scene_count": len(scenes),
            "scene_number": new_operations[0].get("scene_number") if len(new_operations) == 1 else None,
            "estimated_credits": known_subtotal if not unknown else None,
            "estimated_credits_known_subtotal": known_subtotal,
            "estimated_credits_complete": len(unknown) == 0,
            "unestimated_operations": [
                {"provider": entry["provider"], "operation": entry["operation"],
                 "scene_number": entry["scene_number"]}
                for entry in unknown
            ],
        }

    def _request_generation_approval(self, job: Job, project: Project, scenes: list[Scene],
                                     new_operations: list[dict]) -> None:
        current = self.ctx.repo.get(Job, job.id)
        pending = self._pending_generation(current, project, scenes, new_operations)
        self.ctx.repo.update(Job, job.id, progress_metadata={
            **current.progress_metadata, "pending_generation_approval": pending})
        raise AppError("GENERATION_APPROVAL_REQUIRED", details={"generation": pending})

    def _approve_generation(self, job: Job, provider: Provider, operation: str, scene: Scene, *,
                            duration_seconds: float | None = None, resolution: str | None = None,
                            input_characters: int | None = None, estimate=None,
                            request_fingerprint: str = "") -> dict | None:
        if provider.info.is_mock:
            return None
        quota_service.authorize(self.ctx, job, provider, count_call=False,
                                require_paid_approval=False)
        current = self.ctx.repo.get(Job, job.id)
        estimated_credits = None
        if estimate:
            estimated_credits = self._call(
                job, provider, "estimate_credits", estimate, scene=scene,
                seconds=duration_seconds or 0, count_call=False, require_paid_approval=False)
        expected = self._generation_entry(
            provider, operation, scene, duration_seconds=duration_seconds, resolution=resolution,
            input_characters=input_characters, request_fingerprint=request_fingerprint,
            estimated_credits=estimated_credits)
        approved = next((entry for entry in self._approved_operations(current)
                         if self._matches_operation(entry, expected)), None)
        if approved and estimate:
            if estimated_credits is None and provider.info.billing in ("paid", ""):
                raise AppError("GENERATION_COST_UNKNOWN",
                               f"{provider.info.name} no longer provides a usable cost estimate.")
            previous_estimate = approved.get("estimated_credits")
            if (estimated_credits is not None
                    and (previous_estimate is None or estimated_credits > previous_estimate)):
                expected["estimated_credits"] = estimated_credits
                self._request_generation_approval(
                    current, self.ctx.repo.get(Project, job.project_id),
                    project_service.project_scenes(self.ctx, job.project_id), [expected])
        elif approved is None:
            if estimated_credits is None and provider.info.billing in ("paid", ""):
                raise AppError("GENERATION_COST_UNKNOWN",
                               f"Cannot estimate the cost of {provider.info.name} {operation}.")
            self._request_generation_approval(
                current, self.ctx.repo.get(Project, job.project_id),
                project_service.project_scenes(self.ctx, job.project_id), [expected])
        elif estimate and estimated_credits is None and provider.info.billing in ("paid", ""):
            raise AppError("GENERATION_COST_UNKNOWN",
                           f"{provider.info.name} no longer provides a usable cost estimate.")

        self._reserve_generation_budget(current, approved)
        return approved

    def _reserve_generation_budget(self, job: Job, operation: dict) -> None:
        if operation is None:
            return
        current = self.ctx.repo.get(Job, job.id)
        approval = current.progress_metadata.get("generation_approval")
        if not isinstance(approval, dict):
            raise AppError("GENERATION_APPROVAL_REQUIRED")
        reserved = set(approval.get("reserved_operation_ids", []))
        operation_id = operation["operation_id"]
        if operation_id in reserved:
            return
        estimate = operation.get("estimated_credits")
        if estimate is not None:
            budget = approval.get("approved_budget_credits", 0)
            if budget is not None:
                committed = 0.0
                for entry in approval.get("operations", []):
                    if entry.get("operation_id") not in reserved:
                        continue
                    actual = entry.get("actual_credits")
                    recorded = actual if actual is not None else entry.get("estimated_credits")
                    if recorded is None:
                        raise AppError("GENERATION_COST_UNKNOWN",
                                       "Cannot enforce a credit budget while a reserved operation is unestimated.")
                    committed += recorded
                if committed + estimate > budget:
                    raise AppError("GENERATION_APPROVAL_REQUIRED",
                                   "The approved generation credit budget has been reached.")
        reserved.add(operation_id)
        self.ctx.repo.update(Job, job.id, progress_metadata={
            **current.progress_metadata,
            "generation_approval": {
                **approval, "reserved_operation_ids": sorted(reserved)}})

    def _release_generation_reservation(self, job_id: str, operation_id: str) -> None:
        current = self.ctx.repo.get(Job, job_id)
        approval = current.progress_metadata.get("generation_approval")
        if not isinstance(approval, dict):
            return
        reserved = set(approval.get("reserved_operation_ids", []))
        reserved.discard(operation_id)
        self.ctx.repo.update(Job, job_id, progress_metadata={
            **current.progress_metadata, "generation_approval": {
                **approval, "reserved_operation_ids": sorted(reserved)}})

    def _record_generation_credits(self, job: Job, provider: Provider, scene: Scene,
                                   credits: float | None) -> dict | None:
        if credits is None:
            return None
        current = self.ctx.repo.get(Job, job.id)
        approval = current.progress_metadata.get("generation_approval")
        if not isinstance(approval, dict):
            return None
        operation = "video" if scene.scene_type == "cinematic" else "talking_photo"
        operation_id = f"{provider.info.name}:{operation}:{scene.id}:{scene.attempts}"
        operations = []
        found = None
        for entry in approval.get("operations", []):
            if entry.get("operation_id") == operation_id:
                found = {**entry, "actual_credits": credits}
                operations.append(found)
            else:
                operations.append(entry)
        if found is not None:
            self.ctx.repo.update(Job, job.id, progress_metadata={
                **current.progress_metadata,
                "generation_approval": {**approval, "operations": operations}})
        return found

    def _asset(self, project_id: str, asset_type: str, scene_id: str | None = None) -> Asset | None:
        filters = {"project_id": project_id, "asset_type": asset_type}
        if scene_id:
            filters["scene_id"] = scene_id
        rows = self.ctx.repo.list(Asset, **filters)
        return rows[-1] if rows else None

    def _need(self, project_id: str, asset_type: str, scene_id: str | None = None) -> Asset:
        asset = self._asset(project_id, asset_type, scene_id)
        if asset is None:
            raise AppError("MEDIA_INVALID", f"A required {asset_type} file is missing.")
        return asset

    def _path(self, asset: Asset) -> Path:
        return self.ctx.storage.path(asset.storage_key)

    @staticmethod
    def _prompt(project: Project, scene: Scene, character_sheet: str = "") -> str:
        parts = [scene.visual_prompt, f"Style: {project.style}",
                 "Do not include visible text, logos, or watermarks."]
        if character_sheet:
            parts.append(f"Recurring character sheet: {character_sheet}")
        for label, value in (("Camera", scene.camera_movement), ("Camera framing", scene.camera_framing),
                             ("Lighting", scene.lighting), ("Environment", scene.environment),
                             ("Character ID", scene.character_id), ("Characters", scene.characters),
                             ("Character action", scene.character_action),
                             ("Facial expression", scene.facial_expression)):
            if value:
                parts.append(f"{label}: {value}")
        return ". ".join(parts)

    def _elevenlabs_selected(self) -> bool:
        speech = self.ctx.providers.get("speech")
        return speech is not None and speech.info.name == "elevenlabs"

    def _elevenlabs_ready(self) -> bool:
        speech = self.ctx.providers.get("speech")
        return self._elevenlabs_selected() and not speech.info.missing

    def _video_request(self, project: Project, scene: Scene, provider: Provider,
                       character_sheet: str) -> tuple[VideoRequest, str]:
        reference = self._asset(project.id, "reference_image")
        refs = [self._path(reference)] if reference and provider.info.capabilities.reference_images else []
        resolution = "480p" if provider.info.name == "magic_hour" else project.resolution
        elevenlabs_selected = self._elevenlabs_selected()
        request = VideoRequest(
            self._prompt(project, scene, character_sheet), scene.duration, project.aspect_ratio,
            resolution, refs, idempotency_key=f"{scene.id}-{self._operation_attempt(scene, 'video')}",
            generate_audio=not elevenlabs_selected)
        fingerprint = self._fingerprint(
            request.prompt, request.duration, request.aspect_ratio, request.resolution,
            request.generate_audio, [str(path) for path in request.reference_images])
        return request, fingerprint

    def _prepare_generation_approval(self, job: Job, project: Project, scenes: list[Scene],
                                     todo: list[Scene], character_sheet: str,
                                     providers: dict[str, Provider], needs_presenter_image: bool) -> None:
        candidates: list[tuple[Provider, str, Scene, float | None, str | None,
                               int | None, str, object | None]] = []
        for scene in todo:
            if scene.scene_type == "cinematic" and not scene.provider_task_id:
                provider = providers["video"]
                request, fingerprint = self._video_request(project, scene, provider, character_sheet)
                duration = math.ceil(scene.duration) if provider.info.name == "magic_hour" else scene.duration
                candidates.append((provider, "video", scene, duration, request.resolution, None,
                                   fingerprint, partial(provider.estimate_credits, request)))
            if scene.narration_text and not self._asset(project.id, "narration", scene.id):
                provider = providers.get("speech")
                if provider:
                    speech_estimate = getattr(provider, "estimate_credits", None)
                    candidates.append((provider, "speech", scene, None, None, len(scene.narration_text),
                                       self._fingerprint(scene.narration_text, project.language,
                                                         project.voice_id),
                                       partial(speech_estimate, len(scene.narration_text))
                                       if callable(speech_estimate) else None))
            if scene.scene_type == "presenter" and not scene.provider_task_id:
                provider = providers.get("avatar")
                if provider:
                    candidates.append((provider, "talking_photo", scene, None, "480p", None,
                                       self._fingerprint(scene.narration_text, project.aspect_ratio,
                                                         project.resolution), None))
            if (self.ctx.settings.enable_magic_hour_lip_sync and scene.lip_sync_required
                    and not self._asset(project.id, "lip_sync_video", scene.id)):
                provider = providers.get("avatar")
                if (provider and provider.info.name == "magic_hour"
                        and "lip_sync" in provider.info.capabilities.operations):
                    estimate_lipsync = getattr(provider, "estimate_lip_sync_credits", None)
                    candidates.append((provider, "lip_sync", scene, scene.duration, "480p", None,
                                       self._fingerprint(scene.narration_text, project.aspect_ratio,
                                                         project.resolution, "magic_hour_lip_sync_lite"),
                                       partial(estimate_lipsync, scene.duration)
                                       if estimate_lipsync else None))

        if needs_presenter_image:
            provider = providers["image"]
            scene = next(scene for scene in todo if scene.scene_type == "presenter")
            prompt = ("Front-facing head-and-shoulders portrait of one fictional presenter, looking at "
                      f"camera, mouth closed. {character_sheet or scene.characters} {scene.environment} "
                      f"Style: {project.style}")
            candidates.append((provider, "image", scene, None, None, None,
                               self._fingerprint(prompt, project.aspect_ratio), None))

        additions: list[dict] = []
        current = self.ctx.repo.get(Job, job.id)
        approved = self._approved_operations(current)
        for provider, operation, scene, duration, resolution, input_characters, fingerprint, estimate in candidates:
            if provider.info.is_mock:
                continue
            quota_service.authorize(self.ctx, current, provider, count_call=False,
                                    require_paid_approval=False)
            entry = self._generation_entry(
                provider, operation, scene, duration_seconds=duration, resolution=resolution,
                input_characters=input_characters, request_fingerprint=fingerprint)
            if any(self._matches_operation(saved, entry) for saved in approved):
                continue
            if estimate:
                entry["estimated_credits"] = self._call(
                    current, provider, "estimate_credits", estimate, scene=scene,
                    seconds=duration or 0, count_call=False, require_paid_approval=False)
            if entry["estimated_credits"] is None and provider.info.billing in ("paid", ""):
                raise AppError(
                    "GENERATION_COST_UNKNOWN",
                    f"Cannot estimate the cost of planned {provider.info.name} {operation} generation.",
                    details={"provider": provider.info.name, "operation": operation,
                             "scene_number": scene.scene_number})
            additions.append(entry)

        if additions:
            self._request_generation_approval(current, project, scenes, additions)

    # ---- nodes ------------------------------------------------------------

    def input_node(self, job: Job) -> None:
        if project_service.project_scenes(self.ctx, job.project_id):
            transition(self.ctx, job.id, S.REFERENCE_GENERATING, "Preparing references")
        else:
            transition(self.ctx, job.id, S.SCRIPT_GENERATING, "Writing the script and storyboard")

    def script_node(self, job: Job) -> None:
        project = self.ctx.repo.get(Project, job.project_id)
        llm = self.ctx.providers.get("llm")
        limits = self.ctx.runtime()
        video_provider = (self.ctx.providers.get("video")
                          if project.video_type in ("cinematic", "mixed") else None)
        video_caps = video_provider.info.capabilities if video_provider else None
        whole_second_durations = bool(video_provider and video_provider.info.name == "agnes")
        max_scene_duration = limits["max_scene_duration_seconds"]
        min_scene_duration = 0
        if video_caps:
            max_scene_duration = min(max_scene_duration, video_caps.max_duration)
            min_scene_duration = video_caps.min_duration
            if max_scene_duration < min_scene_duration:
                raise AppError("UNSUPPORTED_CAPABILITY",
                               "The configured scene-duration limit is shorter than the selected "
                               "video provider's minimum clip duration.")
        brief = {"title": project.title, "prompt": project.prompt, "script": project.script,
                 "video_type": project.video_type, "language": project.language, "style": project.style,
                 "target_duration_seconds": project.target_duration, "aspect_ratio": project.aspect_ratio,
                 "max_scenes": limits["max_scenes_per_project"],
                 "min_scene_duration_seconds": min_scene_duration,
                 "max_scene_duration_seconds": max_scene_duration,
                 "whole_second_scene_durations": whole_second_durations}
        # The generated board is a durable checkpoint. If a worker exits after
        # Gemini returns but before the stage transition commits, reuse that
        # response instead of paying for the same generation again. Older
        # storyboards belong to earlier script jobs and are never checkpoints.
        checkpoints = [record for record in self.ctx.repo.list(
            StoryboardRecord, project_id=project.id)
            if job.started_at is not None and record.created_at >= job.started_at]
        checkpoint = max(checkpoints, key=lambda record: record.version) if checkpoints else None
        if checkpoint:
            board = Storyboard.model_validate(checkpoint.content_json)
        else:
            request_profile = (llm.storyboard_request_profile(brief)
                               if hasattr(llm, "storyboard_request_profile") else {})
            board = self._call(job, llm, "storyboard", lambda: llm.generate_storyboard(brief),
                               request_profile=request_profile)
            self._alive(job)
            version = len(self.ctx.repo.list(StoryboardRecord, project_id=project.id)) + 1
            checkpoint = self.ctx.repo.add(StoryboardRecord(
                project_id=project.id, version=version, content_json=board.model_dump()))
        self._alive(job)
        if board.video_type != project.video_type:
            raise AppError("PROVIDER_BAD_RESPONSE", "The model changed the video type.")
        project_service._check_limits(self.ctx, board, project.target_duration)
        if video_caps and any(
            not video_caps.min_duration <= scene.duration_seconds <= max_scene_duration
            for scene in board.scenes if scene.scene_type == "cinematic"
        ):
            raise AppError("PROVIDER_BAD_RESPONSE",
                           "The storyboard includes a cinematic scene outside the selected provider's "
                           f"{video_caps.min_duration:g}-{max_scene_duration:g}s clip limits.")
        if whole_second_durations and any(
            not float(scene.duration_seconds).is_integer()
            for scene in board.scenes if scene.scene_type == "cinematic"
        ):
            raise AppError("PROVIDER_BAD_RESPONSE", "Agnes storyboard scene durations must be whole seconds.")
        transition(self.ctx, job.id, S.AWAITING_STORYBOARD_APPROVAL, "Review the storyboard")
        if project.auto_approve:
            project_service.approve_storyboard(self.ctx, project.id)

    def reference_node(self, job: Job) -> None:
        """Preflight every provider before spending anything, then make the presenter image."""
        project = self.ctx.repo.get(Project, job.project_id)
        scenes = project_service.project_scenes(self.ctx, project.id)
        todo = [s for s in scenes if s.status != "COMPLETED"]
        lip_sync_scenes = [s for s in todo if s.lip_sync_required]
        if lip_sync_scenes:
            board = Storyboard.model_validate(project_service.latest_storyboard(
                self.ctx, project.id).content_json)
            project_service.validate_lip_sync_capability(self.ctx, project, board)
        needed: list[tuple[str, Provider]] = []
        if any(s.scene_type == "cinematic" for s in todo):
            video = self.ctx.providers.get("video")
            caps = video.info.capabilities
            if project.resolution not in caps.resolutions or project.aspect_ratio not in caps.aspect_ratios:
                raise AppError("UNSUPPORTED_CAPABILITY",
                               f"{video.info.name} cannot produce {project.resolution} {project.aspect_ratio}.")
            if any(not caps.min_duration <= s.duration <= caps.max_duration
                   for s in todo if s.scene_type == "cinematic"):
                raise AppError("UNSUPPORTED_CAPABILITY",
                               f"{video.info.name} clips must be between {caps.min_duration:g} and "
                               f"{caps.max_duration:g} seconds.")
            if video.info.name == "agnes" and any(
                not float(s.duration).is_integer() for s in todo if s.scene_type == "cinematic"
            ):
                raise AppError("UNSUPPORTED_CAPABILITY", "Agnes video durations must be whole seconds.")
            needed.append(("video", video))
        presenter = any(s.scene_type == "presenter" for s in todo)
        lip_sync_needed = bool(lip_sync_scenes)
        avatar = self.ctx.providers.get("avatar") if presenter or lip_sync_needed else None
        if presenter:
            needed.append(("avatar", avatar))
        elif (lip_sync_needed and avatar and avatar.info.name == "magic_hour"
              and "lip_sync" in avatar.info.capabilities.operations):
            needed.append(("avatar", avatar))
        if any(s.narration_text and not self._asset(project.id, "narration", s.id) for s in scenes):
            needed.append(("speech", self.ctx.providers.get("speech")))
        needs_presenter_image = presenter and not self._asset(project.id, "presenter_image")
        if needs_presenter_image:
            image = self.ctx.providers.get("image")
            if image is None:
                raise AppError("PRESENTER_IMAGE_REQUIRED",
                               "Upload a presenter portrait or configure an image provider.")
            needed.append(("image", image))
        for _, provider in needed:
            quota_service.authorize(self.ctx, job, provider, count_call=False,
                                    require_paid_approval=False)

        board = project_service.latest_storyboard(self.ctx, project.id)
        character_sheet = str(board.content_json.get("character_sheet", "")).strip()
        self._prepare_generation_approval(
            job, project, scenes, todo, character_sheet,
            {kind: provider for kind, provider in needed}, needs_presenter_image)
        if needs_presenter_image:
            image = self.ctx.providers.get("image")
            first = next(s for s in todo if s.scene_type == "presenter")
            character = character_sheet or first.characters
            prompt = ("Front-facing head-and-shoulders portrait of one fictional presenter, looking at "
                      f"camera, mouth closed. {character} {first.environment} Style: {project.style}")
            with tempfile.TemporaryDirectory(dir=self.ctx.tmp) as folder:
                out = Path(folder) / "presenter.png"
                note(self.ctx, job.id, "Generating the presenter image")
                self._approve_generation(
                    job, image, "image", first, request_fingerprint=self._fingerprint(
                        prompt, project.aspect_ratio))
                self._call(job, image, "image", lambda: image.generate_image(prompt, project.aspect_ratio, out))
                add_asset(self.ctx, project.id, "presenter_image", out, provider=image.info.name,
                          metadata={"prompt": prompt, "status": "completed"})
        transition(self.ctx, job.id, S.SCENE_GENERATING, "Generating cinematic scenes")

    def video_node(self, job: Job) -> float | None:
        project = self.ctx.repo.get(Project, job.project_id)
        board = project_service.latest_storyboard(self.ctx, project.id)
        character_sheet = str(board.content_json.get("character_sheet", "")).strip()

        def request_for(provider, scene: Scene) -> VideoRequest:
            return self._video_request(project, scene, provider, character_sheet)[0]

        def submit(provider, scene: Scene) -> str:
            return provider.submit(request_for(provider, scene))

        def estimate(provider, scene: Scene) -> int | None:
            return provider.estimate_credits(request_for(provider, scene))

        def fingerprint(provider, scene: Scene) -> str:
            return self._video_request(project, scene, provider, character_sheet)[1]

        return self._scene_stage(job, "cinematic", "video", submit, resubmit_safe=False,
                                 next_status=S.VOICE_GENERATING, next_message="Generating narration",
                                 estimate=estimate, fingerprint=fingerprint)

    def voice_node(self, job: Job) -> None:
        project = self.ctx.repo.get(Project, job.project_id)
        scenes = [s for s in project_service.project_scenes(self.ctx, project.id) if s.narration_text]
        speech = self.ctx.providers.get("speech")
        for index, scene in enumerate(scenes, start=1):
            self._alive(job)
            if self._asset(project.id, "narration", scene.id):
                continue
            out = self.ctx.storage.path(f"audio/pending/{scene.id}.{speech.extension}")
            submission_states = self.ctx.repo.get(Job, job.id).progress_metadata.get("speech_submissions", {})
            if out.is_file():
                add_asset(self.ctx, project.id, "narration", out, scene_id=scene.id,
                          provider=speech.info.name)
                out.unlink()
                self._set_speech_submission(job.id, scene.id, None)
                continue
            if submission_states.get(scene.id) == "submitting":
                raise AppError("SUBMISSION_UNCERTAIN",
                               "The speech request may have been accepted. Reconcile it with the provider "
                               "before retrying.")
            note(self.ctx, job.id, f"Narration {index} of {len(scenes)}", voice_done=index - 1,
                 voice_total=len(scenes))
            approval = self._approve_generation(
                job, speech, "speech", scene, input_characters=len(scene.narration_text),
                request_fingerprint=self._fingerprint(
                    scene.narration_text, project.language, project.voice_id))
            self._set_speech_submission(job.id, scene.id, "submitting")
            out.parent.mkdir(parents=True, exist_ok=True)
            synthesize = partial(speech.synthesize, scene.narration_text, project.language, project.voice_id, out)
            try:
                self._call(job, speech, "tts", synthesize, scene=scene)
            except AppError as exc:
                ambiguous = (exc.code in ("PROVIDER_TIMEOUT", "PROVIDER_BAD_RESPONSE")
                             or exc.code == "PROVIDER_UNAVAILABLE" and not exc.safe_to_resubmit)
                if ambiguous:
                    raise AppError("SUBMISSION_UNCERTAIN",
                                   "The speech request may have been accepted. Reconcile it with the provider "
                                   "before retrying.") from exc
                self._set_speech_submission(job.id, scene.id, None)
                out.unlink(missing_ok=True)
                if approval:
                    self._release_generation_reservation(job.id, approval["operation_id"])
                raise
            add_asset(self.ctx, project.id, "narration", out, scene_id=scene.id,
                      provider=speech.info.name)
            out.unlink()
            self._set_speech_submission(job.id, scene.id, None)
        note(self.ctx, job.id, "Narration ready", voice_done=len(scenes), voice_total=len(scenes))
        transition(self.ctx, job.id, S.LIP_SYNC_GENERATING, "Synchronizing visible speakers")

    def _set_lip_sync_state(self, job_id: str, scene_id: str, value: dict | None) -> None:
        job = self.ctx.repo.get(Job, job_id)
        tasks = dict(job.progress_metadata.get("lip_sync_tasks", {}))
        if value is None:
            tasks.pop(scene_id, None)
        else:
            tasks[scene_id] = value
        self.ctx.repo.update(Job, job_id, progress_metadata={
            **job.progress_metadata, "lip_sync_tasks": tasks})

    def _lip_sync_cinematic_scenes(self, job: Job, project: Project) -> float | None:
        ctx = self.ctx
        scenes = [s for s in project_service.project_scenes(ctx, project.id) if s.lip_sync_required]
        if not scenes:
            return None
        board = Storyboard.model_validate(project_service.latest_storyboard(ctx, project.id).content_json)
        project_service.validate_lip_sync_capability(ctx, project, board)
        avatar = ctx.providers.get("avatar")
        for index, scene in enumerate(scenes, start=1):
            self._alive(job)
            note(ctx, job.id, f"Lip Sync {index} of {len(scenes)}",
                 lip_sync_done=index - 1, lip_sync_total=len(scenes))
            if self._asset(project.id, "lip_sync_video", scene.id):
                continue
            clip = self._need(project.id, "scene_clip", scene.id)
            narration = self._need(project.id, "narration", scene.id)
            video_info = ctx.ff.probe(self._path(clip))
            speech_info = ctx.ff.probe(self._path(narration))
            if not video_info.has_video or speech_info.audio_duration is None:
                raise AppError("MEDIA_INVALID", "Lip Sync needs a valid video and narration audio input.")
            if speech_info.audio_duration > video_info.duration + 0.1:
                raise AppError("UNSUPPORTED_CAPABILITY",
                               "The approved narration is longer than the generated video clip; increase the "
                               "scene duration or shorten its dialogue before Lip Sync.")
            if speech_info.audio_duration > 300:
                raise AppError("UNSUPPORTED_CAPABILITY", "Magic Hour Lip Sync accepts at most 300 seconds of audio.")
            self._approve_generation(
                job, avatar, "lip_sync", scene, duration_seconds=scene.duration,
                resolution="480p",
                estimate=partial(avatar.estimate_lip_sync_credits, scene.duration),
                request_fingerprint=self._fingerprint(
                    scene.narration_text, project.aspect_ratio, project.resolution,
                    "magic_hour_lip_sync_lite"))
            current = ctx.repo.get(Job, job.id)
            state = dict(current.progress_metadata.get("lip_sync_tasks", {})).get(scene.id)
            if state and state.get("task_id"):
                task_id = state["task_id"]
            else:
                attempt = self._operation_attempt(scene, "lip_sync")
                key = (state or {}).get("idempotency_key") or f"{scene.id}-lip-sync-v{attempt}"
                submitted_at = (state or {}).get("submitted_at")
                if submitted_at:
                    from datetime import datetime
                    if (datetime.now(UTC) - datetime.fromisoformat(submitted_at)).total_seconds() > 86_400:
                        raise AppError("SUBMISSION_UNCERTAIN",
                                       "The Lip Sync submission key expired before its project ID was saved.")
                self._set_lip_sync_state(job.id, scene.id, {
                    "state": "submitting", "idempotency_key": key,
                    "attempt": attempt,
                    "submitted_at": submitted_at or utcnow().isoformat(),
                    "speech_asset_id": narration.id, "video_asset_id": clip.id})
                note(ctx, job.id, f"Lip-syncing scene {index} of {len(scenes)}")
                try:
                    task_id = self._call(
                        job, avatar, "lip_sync",
                        partial(avatar.submit_lip_sync, self._path(clip), self._path(narration),
                                speech_info.audio_duration, key),
                        scene=scene, require_paid_approval=False)
                except AppError as exc:
                    if exc.retryable and not exc.safe_to_resubmit:
                        raise AppError(
                            "SUBMISSION_UNCERTAIN",
                            "The Lip Sync request may have been accepted; reconcile it before retrying.",
                        ) from exc
                    if not exc.safe_to_resubmit:
                        self._set_lip_sync_state(job.id, scene.id, None)
                    raise
                state = {"state": "submitted", "task_id": task_id, "idempotency_key": key,
                         "attempt": attempt,
                         "submitted_at": (state or {}).get("submitted_at") or utcnow().isoformat(),
                         "speech_asset_id": narration.id, "video_asset_id": clip.id}
                self._set_lip_sync_state(job.id, scene.id, state)
            status = avatar.poll(task_id)
            if status.state == "pending":
                return ctx.settings.provider_poll_interval_seconds
            if status.state == "failed":
                raise AppError("GENERATION_FAILED", status.error or "Magic Hour Lip Sync failed.")
            with tempfile.TemporaryDirectory(dir=ctx.tmp) as folder:
                out = status.result_path
                if out is None:
                    out = Path(folder) / "lip-sync.mp4"
                    ctx.download(status.result_url, out, ctx.settings.max_download_size_mb * 1024 * 1024)
                info = ctx.ff.probe(out)
                if not info.has_video:
                    raise AppError("MEDIA_INVALID", "Magic Hour Lip Sync output must contain video.")
                if (info.duration + 0.1 < speech_info.duration
                        or abs(info.duration - speech_info.duration) > max(0.75, speech_info.duration * 0.05)):
                    raise AppError(
                        "MEDIA_INVALID", "Lip Sync output does not preserve the complete narration duration.")
                ctx.ff.verify_decodes(out)
                add_asset(ctx, project.id, "lip_sync_video", out, scene_id=scene.id,
                          provider="magic_hour", metadata={
                              "task_id": task_id, "speech_provider": narration.provider,
                              "speech_asset_id": narration.id, "speech_duration_ms": round(speech_info.duration * 1000),
                              "video_asset_id": clip.id, "lip_sync_input_audio_asset_id": narration.id,
                              "final_audio_source": "canonical_narration_asset",
                              "lip_sync_output_audio_streams": info.audio_stream_count,
                              "sync_status": "duration_validated_manual_review_required",
                              "generation_version": scene.attempts, "lip_sync_quality_verified": False})
            self._set_lip_sync_state(job.id, scene.id, {**state, "state": "completed"})
            note(ctx, job.id, f"Scene {scene.scene_number} lip-sync output ready for review",
                 lip_sync_done=index, lip_sync_total=len(scenes))
            self._record_generation_credits(job, avatar, scene, status.credits_charged)
        if scenes:
            note(ctx, job.id, "Lip Sync ready", lip_sync_done=len(scenes),
                 lip_sync_total=len(scenes))
        return None

    def presenter_node(self, job: Job) -> float | None:
        project = self.ctx.repo.get(Project, job.project_id)
        delay = self._lip_sync_cinematic_scenes(job, project)
        if delay:
            return delay
        lip_sync_scenes = [scene for scene in project_service.project_scenes(self.ctx, project.id)
                           if scene.lip_sync_required]
        current = self.ctx.repo.get(Job, job.id)
        if (lip_sync_scenes and current.progress_metadata.get("lip_sync_review_approved") is not True
                and all(self._asset(project.id, "lip_sync_video", scene.id) for scene in lip_sync_scenes)):
            transition(self.ctx, job.id, S.AWAITING_LIP_SYNC_REVIEW,
                       "Review every Lip Sync scene before composition")
            return None

        def submit(provider, scene: Scene) -> str:
            audio = self._need(project.id, "narration", scene.id)
            image = self._asset(project.id, "presenter_image")
            if not image:
                raise AppError("PRESENTER_IMAGE_REQUIRED")
            return provider.submit(AvatarRequest(
                self._path(image), self._path(audio), audio.duration or 0, project.aspect_ratio,
                project.resolution, idempotency_key=f"{scene.id}-{scene.attempts}"))

        def fingerprint(_provider, scene: Scene) -> str:
            return self._fingerprint(scene.narration_text, project.aspect_ratio, project.resolution)

        return self._scene_stage(job, "presenter", "avatar", submit, resubmit_safe=False,
                                 next_status=S.ASSET_VALIDATING, next_message="Validating assets",
                                 fingerprint=fingerprint)

    def _scene_stage(self, job: Job, scene_type: str, kind: str, submit, *, resubmit_safe: bool,
                     next_status: S, next_message: str, estimate=None, fingerprint=None) -> float | None:
        ctx = self.ctx
        scenes = [s for s in project_service.project_scenes(ctx, job.project_id)
                  if s.scene_type == scene_type]
        provider = ctx.providers.get(kind) if scenes else None
        pending = 0
        for scene in scenes:
            self._alive(job)
            scene = ctx.repo.get(Scene, scene.id)
            if scene.status in ("COMPLETED", "FAILED", "CANCELLED"):
                continue
            try:
                if not scene.provider_task_id:
                    if pending:
                        continue
                    audio = self._asset(job.project_id, "narration", scene.id) if kind == "avatar" else None
                    duration = (audio.duration if audio and audio.duration else scene.duration)
                    if kind == "video" and provider.info.name == "magic_hour":
                        duration = math.ceil(duration)
                    resolution = "480p" if provider.info.name == "magic_hour" else (
                        self.ctx.repo.get(Project, job.project_id).resolution)
                    self._submit(job, provider, scene, submit, resubmit_safe,
                                 operation="video" if kind == "video" else "talking_photo",
                                 duration_seconds=duration, resolution=resolution,
                        input_characters=(len(scene.narration_text)
                                          if kind == "speech" else None),
                        estimate=(partial(estimate, provider, scene) if estimate else None),
                        request_fingerprint=(fingerprint(provider, scene) if fingerprint else ""))
                    pending += 1
                    break
                elif not self._poll(job, provider, scene):
                    pending += 1
            except AppError as exc:
                status = ("PAUSED" if exc.code in QUOTA_CODES else
                          "FAILED")
                log.warning("Scene generation status job_id=%s scene_id=%s scene_number=%s "
                            "status=%s provider=%s adapter=%s mode=%s error_code=%s", job.id,
                            scene.id, scene.scene_number, status, provider.info.name,
                            type(provider).__name__, "mock" if provider.info.is_mock else "real",
                            exc.code)
                if exc.code in QUOTA_CODES or exc.code.startswith("PAID_") \
                        or exc.code == "GENERATION_APPROVAL_REQUIRED":
                    raise
                ctx.repo.update(Scene, scene.id, status="FAILED", error_code=exc.code,
                                error_message=exc.message)
                note(ctx, job.id, f"Scene {scene.scene_number} failed: {exc.message}")

        current = [ctx.repo.get(Scene, s.id) for s in scenes]
        done = sum(s.status == "COMPLETED" for s in current)
        if scenes:
            ctx.repo.update(Job, job.id, progress_metadata={
                **ctx.repo.get(Job, job.id).progress_metadata,
                f"{scene_type}_done": done, f"{scene_type}_total": len(current)})
        if pending and provider:
            return 0.01 if provider.info.is_mock else ctx.settings.provider_poll_interval_seconds
        failed = [s for s in current if s.status != "COMPLETED"]
        if failed:
            # A failed presenter scene is never replaced by a cinematic clip.
            first = failed[0]
            raise AppError(first.error_code or "GENERATION_FAILED",
                           f"Scene {first.scene_number}: {first.error_message or first.status}",
                           details={"scene_id": first.id})
        transition(ctx, job.id, next_status, next_message)
        return None

    def _submit(self, job: Job, provider, scene: Scene, submit, resubmit_safe: bool, *,
                operation: str, duration_seconds: float, resolution: str, estimate=None,
                input_characters: int | None = None, request_fingerprint: str = "") -> None:
        if scene.submit_state == "submitting" and not resubmit_safe:
            raise AppError("SUBMISSION_UNCERTAIN")
        approval = self._approve_generation(
            job, provider, operation, scene, duration_seconds=duration_seconds,
            resolution=resolution, input_characters=input_characters, estimate=estimate,
            request_fingerprint=request_fingerprint)
        attempts = scene.attempts if scene.submit_state == "submitting" else scene.attempts + 1
        scene = self.ctx.repo.update(Scene, scene.id, submit_state="submitting", attempts=attempts,
                                     status="SUBMITTING", provider_name=provider.info.name)
        log.info("Scene generation status job_id=%s scene_id=%s scene_number=%s status=SUBMITTING "
                 "provider=%s adapter=%s mode=%s", job.id, scene.id, scene.scene_number,
                 provider.info.name, type(provider).__name__,
                 "mock" if provider.info.is_mock else "real")
        try:
            task_id = self._call(job, provider, "submit", lambda: submit(provider, scene), scene=scene,
                                 seconds=scene.duration)
        except AppError as exc:
            ambiguous = (exc.code in ("PROVIDER_TIMEOUT", "PROVIDER_BAD_RESPONSE")
                         or exc.code == "PROVIDER_UNAVAILABLE" and not exc.safe_to_resubmit)
            if ambiguous and not resubmit_safe:
                raise AppError("SUBMISSION_UNCERTAIN") from exc
            self.ctx.repo.update(Scene, scene.id, submit_state="", status="PENDING")
            if approval and not ambiguous:
                self._release_generation_reservation(job.id, approval["operation_id"])
            raise
        self.ctx.repo.update(Scene, scene.id, provider_task_id=task_id, submit_state="submitted",
                             submitted_at=utcnow(), status="SUBMITTED")
        log.info("Scene generation status job_id=%s scene_id=%s scene_number=%s status=SUBMITTED "
                 "provider=%s adapter=%s mode=%s", job.id, scene.id, scene.scene_number,
                 provider.info.name, type(provider).__name__,
                 "mock" if provider.info.is_mock else "real")
        note(self.ctx, job.id, f"Scene {scene.scene_number} submitted to {provider.info.name}")

    def _poll(self, job: Job, provider, scene: Scene) -> bool:
        age = (utcnow() - scene.submitted_at).total_seconds() if scene.submitted_at else 0
        try:
            status = provider.poll(scene.provider_task_id)
            if status.state == "pending":
                if age > self.ctx.settings.provider_task_timeout_seconds:
                    raise AppError("PROVIDER_TIMEOUT", "The generation task did not finish in time.",
                                   retryable=False)
                if scene.status != "PROCESSING":
                    self.ctx.repo.update(Scene, scene.id, status="PROCESSING")
                return False
            if status.state == "failed":
                raise AppError("GENERATION_FAILED", status.error)
            with tempfile.TemporaryDirectory(dir=self.ctx.tmp) as folder:
                out = status.result_path
                result_source = "local_path"
                if out is None:
                    out = Path(folder) / "clip.mp4"
                    self.ctx.download(status.result_url, out,
                                      self.ctx.settings.max_download_size_mb * 1024 * 1024)
                    result_source = "downloaded_url"
                info = self.ctx.ff.probe(out)
                if not info.has_video or info.duration <= 0:
                    raise AppError("MEDIA_INVALID", "The generated clip has no usable video.")
                # Provider audio is optional: ElevenLabs narration is composed separately,
                # and Magic Hour may be explicitly asked to return a silent video.
                asset = add_asset(self.ctx, scene.project_id, "scene_clip", out, scene_id=scene.id,
                                  provider=provider.info.name,
                                  metadata={"task_id": scene.provider_task_id,
                                            "model": provider.info.model or "unspecified",
                                            "verification": provider.info.verification})
                log.info("Scene generation status job_id=%s scene_id=%s scene_number=%s "
                         "status=COMPLETED provider=%s adapter=%s mode=%s result_source=%s "
                         "asset_id=%s", job.id, scene.id, scene.scene_number, provider.info.name,
                         type(provider).__name__, "mock" if provider.info.is_mock else "real",
                         result_source, asset.id)
        except AppError as exc:
            # Keep polling on transient problems; the task itself may still be fine.
            transient = exc.code in ("PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "RATE_LIMITED",
                                     "DOWNLOAD_FAILED") and exc.retryable
            if transient and age <= self.ctx.settings.provider_task_timeout_seconds:
                return False
            raise
        if status.credits_charged is not None:
            self.ctx.repo.add(ProviderUsage(provider=provider.info.name, observation="credits_charged",
                                            value=status.credits_charged))
        self.ctx.repo.update(Scene, scene.id, status="COMPLETED", error_code=None, error_message=None)
        note(self.ctx, job.id, f"Scene {scene.scene_number} clip ready")
        approved_operation = self._record_generation_credits(
            job, provider, self.ctx.repo.get(Scene, scene.id), status.credits_charged)
        if approved_operation and status.credits_charged is not None:
            current_job = self.ctx.repo.get(Job, job.id)
            approval = current_job.progress_metadata.get("generation_approval", {})
            reserved = set(approval.get("reserved_operation_ids", []))
            committed_values = [
                entry.get("actual_credits") if entry.get("actual_credits") is not None
                else entry.get("estimated_credits")
                for entry in approval.get("operations", [])
                if entry.get("operation_id") in reserved]
            committed = (sum(committed_values)
                         if all(value is not None for value in committed_values) else None)
            estimate = approved_operation.get("estimated_credits")
            estimate_increased = (
                (estimate is None and status.credits_charged > 0)
                or (estimate is not None and status.credits_charged > estimate)
            )
            budget = approval.get("approved_budget_credits")
            if estimate_increased or (budget is not None and committed is not None and committed > budget):
                revised = {**approved_operation,
                           "estimated_credits": (status.credits_charged if estimate is None
                                                 else max(estimate, status.credits_charged))}
                self._request_generation_approval(
                    current_job, self.ctx.repo.get(Project, job.project_id),
                    project_service.project_scenes(self.ctx, job.project_id), [revised])
        return True

    def _set_speech_submission(self, job_id: str, scene_id: str, state: str | None) -> None:
        job = self.ctx.repo.get(Job, job_id)
        states = dict(job.progress_metadata.get("speech_submissions", {}))
        if state is None:
            states.pop(scene_id, None)
        else:
            states[scene_id] = state
        self.ctx.repo.update(Job, job_id, progress_metadata={
            **job.progress_metadata, "speech_submissions": states})

    def validation_node(self, job: Job) -> None:
        ctx = self.ctx
        scenes = project_service.project_scenes(ctx, job.project_id)
        if not scenes or [s.scene_number for s in scenes] != list(range(1, len(scenes) + 1)):
            raise AppError("MEDIA_INVALID", "Scene order is inconsistent.")
        for scene in scenes:
            try:
                clip = self._asset(job.project_id, "scene_clip", scene.id)
                if not clip:
                    raise AppError("MEDIA_INVALID", "the clip is missing")
                info = ctx.ff.probe(self._path(clip))
                ctx.ff.verify_decodes(self._path(clip))
                if clip.metadata_json.get("verification") != "mock":
                    ctx.ff.verify_visual_quality(self._path(clip))
                audio = self._asset(job.project_id, "narration", scene.id)
                if scene.narration_text:
                    if not audio or not ctx.ff.probe(self._path(audio)).has_audio:
                        raise AppError("MEDIA_INVALID", "narration audio is missing")
                synced = self._asset(job.project_id, "lip_sync_video", scene.id)
                if synced:
                    synced_info = ctx.ff.probe(self._path(synced))
                    manifest = synced.metadata_json
                    if (not scene.lip_sync_required or not audio or manifest.get("speech_asset_id") != audio.id
                            or manifest.get("video_asset_id") != clip.id
                            or manifest.get("final_audio_source") != "canonical_narration_asset"
                            or manifest.get("lip_sync_input_audio_asset_id") != audio.id
                            or not synced_info.has_video
                            or synced_info.duration + 0.1 < (audio.duration or 0)
                            or abs(synced_info.duration - (audio.duration or 0))
                            > max(0.75, (audio.duration or 0) * 0.05)):
                        raise AppError(
                            "MEDIA_INVALID",
                            "Lip-sync output does not match the approved narration and source video.",
                        )
                if scene.scene_type == "presenter":
                    # The presenter render receives the saved narration; final mixing still
                    # selects that canonical file independently of provider output audio.
                    if (not audio or not info.has_video or info.duration + 0.1 < (audio.duration or 0)
                            or abs(info.duration - (audio.duration or 0)) > 0.75):
                        raise AppError("MEDIA_INVALID", "presenter video and narration lengths do not match")
            except AppError as exc:
                ctx.repo.update(Scene, scene.id, status="FAILED", error_code=exc.code,
                                error_message=exc.message)
                raise AppError("MEDIA_INVALID", f"Scene {scene.scene_number}: {exc.message}",
                               details={"scene_id": scene.id}) from exc
        transition(ctx, job.id, S.COMPOSING, "Composing the final video")

    def composition_node(self, job: Job) -> None:
        ctx = self.ctx
        project = ctx.repo.get(Project, job.project_id)
        scenes = project_service.project_scenes(ctx, project.id)
        work = ctx.tmp / f"compose-{job.id}"
        clean_workdir(work)
        inputs = []
        for scene in scenes:
            original_clip = self._need(project.id, "scene_clip", scene.id)
            synced_clip = (self._asset(project.id, "lip_sync_video", scene.id)
                           if scene.lip_sync_required else None)
            clip = synced_clip or original_clip
            audio = self._asset(project.id, "narration", scene.id)
            # The exact approved narration asset owns dialogue for every scene. This
            # discards any audio carried by LTX, Talking Photo, or Lip Sync output.
            keep_clip_audio = (
                scene.scene_type == "cinematic" and original_clip.provider == "magic_hour"
                and not audio and not self._elevenlabs_selected())
            cues = None
            if project.subtitles and audio and ctx.providers.transcriber:
                cues = ctx.providers.transcriber.transcribe(self._path(audio))
            transition_style = "fade" if project.transition == "fade" and scene.transition == "fade" else "cut"
            inputs.append(SceneInput(
                clip=self._path(clip), duration=scene.duration,
                narration=self._path(audio) if audio else None,
                text=scene.narration_text, transition=transition_style,
                keep_clip_audio=keep_clip_audio, fit_to_narration=scene.scene_type == "presenter",
                cues=cues))
        width, height = target_size(project.aspect_ratio, project.resolution)
        music = self._asset(project.id, "music")
        options = CompositionOptions(width, height, project.narration_volume,
                                     self._path(music) if music else None, project.music_volume,
                                     project.subtitles)

        def step(message: str) -> None:
            self._alive(job)
            note(ctx, job.id, message)

        out = work / "final.mp4"
        try:
            srt, expected = ctx.composer.compose(inputs, out, work, options, step)
            if srt:
                add_asset(ctx, project.id, "subtitles", srt, provider="reel-ai")
            add_asset(ctx, project.id, "final_video", out, provider="ffmpeg",
                      file_name="reel.mp4", metadata={"expected_duration": expected, "validated": False,
                                                      "job_id": job.id})
        finally:
            clean_workdir(work)
        transition(ctx, job.id, S.FINAL_VALIDATING, "Validating the final MP4")

    def final_validation_node(self, job: Job) -> None:
        ctx = self.ctx
        project = ctx.repo.get(Project, job.project_id)
        final = self._asset(project.id, "final_video")
        if not final:
            raise AppError("MEDIA_INVALID", "The final video is missing.")
        width, height = target_size(project.aspect_ratio, project.resolution)
        ctx.composer.validate_final(self._path(final), width, height, final.metadata_json["expected_duration"])
        clips = ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip")
        if any(clip.metadata_json.get("verification") != "mock" for clip in clips):
            ctx.ff.verify_visual_quality(self._path(final))
        ctx.repo.update(Asset, final.id, metadata_json={**final.metadata_json, "validated": True})
        scenes = project_service.project_scenes(ctx, project.id)
        documents = {
            "storyboard": project_service.latest_storyboard(ctx, project.id).content_json,
            "metadata": {"job_id": job.id, "scenes": [
                s.model_dump(mode="json", exclude={"provider_task_id", "submit_state"}) for s in scenes]},
        }
        with tempfile.TemporaryDirectory(dir=ctx.tmp) as folder:
            for kind, content in documents.items():
                path = Path(folder) / f"{kind}.json"
                path.write_text(json.dumps(content, indent=2, ensure_ascii=False))
                add_asset(ctx, project.id, kind, path, provider="reel-ai")
        transition(ctx, job.id, S.COMPLETED, "Video ready")
