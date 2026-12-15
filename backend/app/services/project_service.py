"""User actions. API endpoints are thin wrappers around these functions."""
from __future__ import annotations

from pydantic import ValidationError

from app.container import Context
from app.core.exceptions import AppError
from app.providers.http import observe_http_attempts
from app.schemas.project import ProjectCreate, ProjectUpdate, SceneUpdate
from app.schemas.records import Asset, Job, JobEvent, Project, ProviderCall, Scene, StoryboardRecord, utcnow
from app.schemas.states import ACTIVE
from app.schemas.states import JobStatus as S
from app.schemas.storyboard import Storyboard
from app.services import quota_service
from app.services.job_service import JobInterrupted, transition


def latest_job(ctx: Context, project_id: str) -> Job | None:
    jobs = ctx.repo.list(Job, project_id=project_id)
    return jobs[-1] if jobs else None


def latest_storyboard(ctx: Context, project_id: str) -> StoryboardRecord:
    rows = ctx.repo.list(StoryboardRecord, project_id=project_id)
    if not rows:
        raise AppError("NOT_FOUND", "No storyboard yet.")
    return max(rows, key=lambda r: r.version)


def project_scenes(ctx: Context, project_id: str) -> list[Scene]:
    """Scenes of the approved storyboard, in order."""
    approved = [r for r in ctx.repo.list(StoryboardRecord, project_id=project_id) if r.approved_at]
    if not approved:
        return []
    current = max(approved, key=lambda r: r.version)
    return sorted(ctx.repo.list(Scene, storyboard_id=current.id), key=lambda s: s.scene_number)


def _check_limits(ctx: Context, board: Storyboard) -> None:
    limits = ctx.runtime()
    try:
        board.check_limits(limits["max_scenes_per_project"], limits["max_video_duration_seconds"],
                           limits["max_scene_duration_seconds"])
    except ValueError as exc:
        raise AppError("VALIDATION_ERROR", str(exc)) from exc


def create_project(ctx: Context, data: ProjectCreate, idempotency_key: str | None = None):
    if idempotency_key:
        existing = ctx.repo.list(Project, idempotency_key=idempotency_key)
        if existing:
            return existing[0], latest_job(ctx, existing[0].id)
    limit = ctx.runtime()["max_video_duration_seconds"]
    if data.target_duration > limit:
        raise AppError("VALIDATION_ERROR", f"Target duration is limited to {limit} seconds.")
    video = ctx.providers.get("video")
    if data.video_type != "presenter" and data.resolution not in video.info.capabilities.resolutions:
        raise AppError("UNSUPPORTED_CAPABILITY",
                       f"{video.info.name} supports: {', '.join(video.info.capabilities.resolutions)}")
    if data.video_type in ("presenter", "mixed"):
        avatar = ctx.providers.get("avatar")
        if data.resolution not in avatar.info.capabilities.resolutions:
            raise AppError("UNSUPPORTED_CAPABILITY",
                           f"{avatar.info.name} supports: {', '.join(avatar.info.capabilities.resolutions)} "
                           "for presenter scenes.")
    values = data.model_dump(exclude={"start"})
    narration = values.pop("narration_volume")
    project = ctx.repo.add(Project(**values, narration_volume=narration, idempotency_key=idempotency_key))
    job = new_job(ctx, project.id, start=data.start)
    return ctx.repo.get(Project, project.id), job


def new_job(ctx: Context, project_id: str, start: bool = True) -> Job:
    job = ctx.repo.add(Job(project_id=project_id))
    return start_job(ctx, job.id) if start else job


def start_job(ctx: Context, job_id: str) -> Job:
    transition(ctx, job_id, S.VALIDATING, "Validating input")
    return transition(ctx, job_id, S.QUEUED, "Waiting for a worker")


def generate_script(ctx: Context, project_id: str) -> Job:
    ctx.repo.get(Project, project_id)
    job = latest_job(ctx, project_id)
    if job and job.status == S.DRAFT:
        return start_job(ctx, job.id)
    if job and job.status in ACTIVE:
        raise AppError("CONFLICT", "Generation is already running.")
    if project_scenes(ctx, project_id):
        raise AppError("CONFLICT", "The storyboard is already approved. Create a new project to rewrite it.")
    if job and job.status != S.CANCELLED:
        transition(ctx, job.id, S.CANCELLED, "Replaced by a new script request")
    return new_job(ctx, project_id)


def save_storyboard(ctx: Context, project_id: str, content: dict) -> StoryboardRecord:
    job = latest_job(ctx, project_id)
    if not job or job.status != S.AWAITING_STORYBOARD_APPROVAL:
        raise AppError("CONFLICT", "The storyboard can only be edited while it awaits approval.")
    try:
        board = Storyboard.model_validate(content)
    except ValidationError as exc:
        raise AppError("VALIDATION_ERROR", "; ".join(e["msg"] for e in exc.errors()[:5])) from exc
    _check_limits(ctx, board)
    version = latest_storyboard(ctx, project_id).version + 1
    return ctx.repo.add(StoryboardRecord(project_id=project_id, version=version,
                                         content_json=board.model_dump()))


def approve_storyboard(ctx: Context, project_id: str, version: int | None = None) -> Job:
    job = latest_job(ctx, project_id)
    if not job or job.status != S.AWAITING_STORYBOARD_APPROVAL:
        raise AppError("CONFLICT", "No storyboard is waiting for approval.")
    record = latest_storyboard(ctx, project_id)
    if version is not None and version != record.version:
        raise AppError("CONFLICT", "The storyboard changed. Reload and review it again.")
    board = Storyboard.model_validate(record.content_json)
    _check_limits(ctx, board)
    # Move the state first: a concurrent double approval fails here, before scenes are created.
    job = transition(ctx, job.id, S.REFERENCE_GENERATING, "Preparing references")
    ctx.repo.update(StoryboardRecord, record.id, approved_at=utcnow())
    for item in board.scenes:
        ctx.repo.add(Scene(
            project_id=project_id, storyboard_id=record.id, scene_number=item.scene_number,
            scene_type=item.scene_type, duration=item.duration_seconds, visual_prompt=item.visual_prompt,
            narration_text=item.voiceover_text, camera_movement=item.camera_movement,
            lighting=item.lighting, environment=item.environment, characters=item.characters,
            transition=item.transition))
    return job


def rewrite_prompt(ctx: Context, project_id: str, scene_number: int, instruction: str) -> StoryboardRecord:
    record = latest_storyboard(ctx, project_id)
    board = Storyboard.model_validate(record.content_json)
    if not 1 <= scene_number <= len(board.scenes):
        raise AppError("NOT_FOUND", "Scene not found.")
    job = latest_job(ctx, project_id)
    if not job or job.status != S.AWAITING_STORYBOARD_APPROVAL:
        raise AppError("CONFLICT", "Prompts can be rewritten only while the storyboard awaits approval.")
    llm = ctx.providers.get("llm")
    quota_service.authorize(ctx, job, llm)
    status, code = "failed", None
    attempt_diagnostics = []
    request_metadata = {}
    response_metadata = {}

    def record_attempt(event: dict) -> None:
        if llm.info.name != "gemini":
            return
        attempt_diagnostics.append(event)
        request_metadata.update(
            correlation_id=event["correlation_id"], method=event["method"], path=event["path"])
        response_metadata.update(
            attempt_diagnostics=attempt_diagnostics,
            http_status=event.get("http_status"),
            response_metadata=event.get("response_metadata", {}),
            total_duration_ms=event["total_duration_ms"])

    try:
        with observe_http_attempts(record_attempt):
            prompt = llm.rewrite_scene(board.scenes[scene_number - 1], instruction[:500])
        status = "succeeded"
    except AppError as exc:
        code = exc.code
        if llm.info.name == "gemini":
            response_metadata.update(exc.details)
        quota_service.record_failure(ctx, llm.info.name, exc)
        raise
    finally:
        ctx.repo.add(ProviderCall(job_id=job.id, provider=llm.info.name, operation="rewrite_scene",
                                  model=llm.info.model, status=status, error_code=code,
                                  request_metadata=request_metadata,
                                  response_metadata=response_metadata))
    board.scenes[scene_number - 1].visual_prompt = prompt
    return save_storyboard(ctx, project_id, board.model_dump())


def _reset_scene(ctx: Context, scene: Scene, *, drop_narration: bool) -> None:
    if scene.error_code == "SUBMISSION_UNCERTAIN" or scene.submit_state == "submitting":
        raise AppError("SUBMISSION_UNCERTAIN")
    types = ["scene_clip"] + (["narration"] if drop_narration else [])
    for asset_type in types:
        # Files stay on disk for history; only the scene link is removed.
        for asset in ctx.repo.list(Asset, scene_id=scene.id, asset_type=asset_type):
            ctx.repo.update(Asset, asset.id, scene_id=None)
    ctx.repo.update(Scene, scene.id, status="PENDING", provider_task_id=None, submit_state="",
                    submitted_at=None, error_code=None, error_message=None)


def _editable_job(ctx: Context, project_id: str) -> Job:
    job = latest_job(ctx, project_id)
    if not job or job.status in ACTIVE or job.status in (S.CANCELLED, S.AWAITING_STORYBOARD_APPROVAL):
        raise AppError("CONFLICT", "Scenes can be changed only when the job is stopped after approval.")
    if job.error_code == "GENERATION_APPROVAL_REQUIRED":
        pending = job.progress_metadata.get("pending_generation_approval")
        scene_number = pending.get("scene_number") if isinstance(pending, dict) else None
        operation = f" for scene {scene_number}" if scene_number else ""
        raise AppError(
            "CONFLICT",
            f"Job generation approval{operation} is pending. "
            "Approve it or cancel the job before editing or regenerating scenes.",
        )
    _ensure_no_uncertain_submission(ctx, job)
    return job


def _ensure_no_uncertain_submission(ctx: Context, job: Job) -> None:
    scenes = project_scenes(ctx, job.project_id)
    if (job.error_code == "SUBMISSION_UNCERTAIN"
            or any(scene.error_code == "SUBMISSION_UNCERTAIN" or scene.submit_state == "submitting"
                   for scene in scenes)):
        raise AppError("SUBMISSION_UNCERTAIN")


def update_scene(ctx: Context, scene_id: str, data: SceneUpdate) -> Scene:
    scene = ctx.repo.get(Scene, scene_id)
    _editable_job(ctx, scene.project_id)
    changes = data.model_dump(exclude_none=True)
    mapping = {"voiceover_text": "narration_text", "duration_seconds": "duration"}
    fields = {mapping.get(k, k): v for k, v in changes.items()}
    merged = scene.model_copy(update=fields)
    if merged.scene_type == "presenter" and not merged.narration_text:
        raise AppError("VALIDATION_ERROR", "A presenter scene needs narration.")
    if merged.duration > ctx.runtime()["max_scene_duration_seconds"]:
        raise AppError("VALIDATION_ERROR", "The scene is too long.")
    if fields:
        _reset_scene(ctx, scene, drop_narration="narration_text" in fields)
        ctx.repo.update(Scene, scene_id, **fields)
    return ctx.repo.get(Scene, scene_id)


def regenerate_scene(ctx: Context, scene_id: str) -> Job:
    scene = ctx.repo.get(Scene, scene_id)
    job = _editable_job(ctx, scene.project_id)
    _reset_scene(ctx, scene, drop_narration=False)
    quota_service.clear_cooldowns(ctx)
    return transition(ctx, job.id, S.REFERENCE_GENERATING, f"Regenerating scene {scene.scene_number}")


def cancel_scene(ctx: Context, scene_id: str) -> Scene:
    """Stops tracking the scene. Provider-side tasks may still run and be billed."""
    scene = ctx.repo.get(Scene, scene_id)
    if scene.status == "COMPLETED":
        raise AppError("CONFLICT", "A completed scene cannot be cancelled.")
    return ctx.repo.update(Scene, scene_id, status="CANCELLED")


def retry_job(ctx: Context, job_id: str) -> Job:
    job = ctx.repo.get(Job, job_id)
    _ensure_no_uncertain_submission(ctx, job)
    if job.error_code == "GENERATION_APPROVAL_REQUIRED":
        raise AppError("CONFLICT", "Approve the planned job generation or cancel; retry cannot bypass approval.")
    if job.status not in (S.FAILED, S.PAUSED_QUOTA, S.AWAITING_USER_APPROVAL):
        raise AppError("CONFLICT", "Only failed or paused jobs can be retried.")
    quota_service.clear_cooldowns(ctx)
    scenes = project_scenes(ctx, job.project_id)
    for scene in scenes:
        if scene.status in ("FAILED", "CANCELLED"):
            if scene.provider_task_id:
                ctx.repo.update(Scene, scene.id, status="SUBMITTED", submit_state="submitted",
                                error_code=None,
                                error_message=None)
            else:
                _reset_scene(ctx, scene, drop_narration=False)
    terminal_event = next((event for event in reversed(ctx.repo.list(JobEvent, job_id=job_id))
                           if event.to_status == job.status and event.from_status in ACTIVE), None)
    target = S(terminal_event.from_status) if terminal_event else (
        S.REFERENCE_GENERATING if scenes else S.QUEUED)
    return transition(ctx, job_id, target, "Retrying")


def approve_paid(ctx: Context, job_id: str) -> Job:
    job = ctx.repo.get(Job, job_id)
    _ensure_no_uncertain_submission(ctx, job)
    if job.error_code == "GENERATION_APPROVAL_REQUIRED":
        raise AppError("CONFLICT", "Use the job-level generation approval for the planned operations.")
    if job.status != S.AWAITING_USER_APPROVAL:
        raise AppError("CONFLICT", "This job is not waiting for paid approval.")
    if not ctx.settings.enable_paid_providers:
        raise AppError("PAID_PROVIDERS_DISABLED")
    ctx.repo.update(Job, job_id, paid_approved=True)
    return retry_job(ctx, job_id)


def approve_generation(ctx: Context, job_id: str, approval_key: str) -> Job:
    job = ctx.repo.get(Job, job_id)
    pending = job.progress_metadata.get("pending_generation_approval")
    history = job.progress_metadata.get("generation_approval_history", [])
    already_approved = any(
        isinstance(item, dict) and item.get("key") == approval_key for item in history)
    if already_approved and (not isinstance(pending, dict) or pending.get("key") != approval_key):
        return job
    if (job.status != S.AWAITING_USER_APPROVAL or job.error_code != "GENERATION_APPROVAL_REQUIRED"
            or not isinstance(pending, dict) or pending.get("key") != approval_key):
        raise AppError("CONFLICT", "This approval is no longer pending. Refresh the job before approving.")
    new_operations = pending.get("new_operations")
    if not isinstance(new_operations, list):
        new_operations = pending.get("operations")
    if not isinstance(new_operations, list):
        new_operations = []
    if not new_operations and pending.get("provider"):
        new_operations = [pending]
    previous = job.progress_metadata.get("generation_approval")
    previous = previous if isinstance(previous, dict) else {}
    operations = {
        entry.get("operation_id", f"{entry.get('provider')}:{entry.get('operation')}:{entry.get('scene_id')}"):
            entry
        for entry in previous.get("operations", [])
        if isinstance(entry, dict)
    }
    for entry in new_operations:
        if isinstance(entry, dict):
            operation_id = entry.get(
                "operation_id", f"{entry.get('provider')}:{entry.get('operation')}:{entry.get('scene_id')}")
            operations[operation_id] = entry
    approved_operations = list(operations.values())
    estimates = [entry.get("estimated_credits") for entry in approved_operations
                 if isinstance(entry.get("estimated_credits"), (int, float))]
    approved_budget = sum(estimates)
    requires_paid_approval = (
        ctx.settings.require_paid_generation_approval
        and any(entry.get("billing") in ("paid", "") for entry in approved_operations)
    )
    generation_approval = {
        **previous,
        "operations": approved_operations,
        "approved_budget_credits": approved_budget,
        "estimated_credits_complete": all(
            entry.get("estimated_credits") is not None for entry in approved_operations),
        "reserved_operation_ids": previous.get("reserved_operation_ids", []),
        "approved_at": utcnow().isoformat(),
    }
    progress = {
        **job.progress_metadata,
        "pending_generation_approval": None,
        "generation_approval": generation_approval,
        "generation_approval_history": [
            *job.progress_metadata.get("generation_approval_history", []),
            {key: value for key, value in pending.items() if key != "new_operations"}
            | {"approved_at": utcnow().isoformat()},
        ],
    }
    try:
        return transition(ctx, job_id, S.REFERENCE_GENERATING, "Provider generation approved",
                          progress_metadata=progress,
                          paid_approved=(job.paid_approved or requires_paid_approval))
    except JobInterrupted as exc:
        current = ctx.repo.get(Job, job_id)
        history = current.progress_metadata.get("generation_approval_history", [])
        if any(isinstance(item, dict) and item.get("key") == approval_key for item in history):
            return current
        raise AppError("CONFLICT", "The job changed before approval was accepted. Refresh the job.") from exc


def approve_agnes_trial(ctx: Context, job_id: str) -> Job:
    if ctx.settings.video_provider != "agnes" or ctx.settings.agnes_billing != "trial":
        raise AppError("TRIAL_GENERATION_DISABLED")
    provider = ctx.providers.get("video")
    if provider.info.name != "agnes" or provider.info.billing != "trial" or provider.info.is_mock:
        raise AppError("TRIAL_GENERATION_DISABLED")
    if provider.info.missing:
        raise AppError("PROVIDER_NOT_CONFIGURED",
                       f"agnes needs: {', '.join(provider.info.missing)}")

    job = ctx.repo.get(Job, job_id)
    _ensure_no_uncertain_submission(ctx, job)
    if job.status != S.AWAITING_USER_APPROVAL or job.error_code != "TRIAL_APPROVAL_REQUIRED":
        raise AppError("CONFLICT", "This job is not waiting for Agnes trial approval.")
    project = ctx.repo.get(Project, job.project_id)
    scenes = project_scenes(ctx, project.id)
    if (project.video_type != "cinematic" or project.target_duration != 4
            or project.resolution != "720p" or len(scenes) != 1
            or project.aspect_ratio not in provider.info.capabilities.aspect_ratios
            or scenes[0].scene_type != "cinematic" or scenes[0].duration != 4
            or not provider.info.capabilities.min_duration <= scenes[0].duration
            <= provider.info.capabilities.max_duration
            or scenes[0].status != "PENDING" or scenes[0].provider_task_id
            or scenes[0].submit_state
            or ctx.repo.list(Asset, scene_id=scenes[0].id, asset_type="scene_clip")):
        raise AppError("VALIDATION_ERROR",
                       "The one-time trial is limited to one unsubmitted 4-second, 720p cinematic scene.")
    if not ctx.repo.reserve_agnes_trial_approval(job_id):
        raise AppError("TRIAL_GENERATION_LIMIT_REACHED")
    return transition(ctx, job_id, S.REFERENCE_GENERATING, "One-time Agnes trial approved")


def cancel_job(ctx: Context, job_id: str) -> Job:
    return transition(ctx, job_id, S.CANCELLED, "Cancelled by user")


def update_project(ctx: Context, project_id: str, data: ProjectUpdate) -> Project:
    return ctx.repo.update(Project, project_id, **data.model_dump(exclude_none=True))


def delete_project(ctx: Context, project_id: str) -> None:
    ctx.repo.get(Project, project_id)
    jobs = ctx.repo.list(Job, project_id=project_id)
    if any(j.status in ACTIVE for j in jobs):
        raise AppError("CONFLICT", "Cancel the running job before deleting the project.")
    for job in jobs:
        ctx.repo.delete(ProviderCall, job_id=job.id)
        ctx.repo.delete(JobEvent, job_id=job.id)
    for kind in (Asset, Scene, StoryboardRecord, Job):
        ctx.repo.delete(kind, project_id=project_id)
    ctx.repo.delete(Project, id=project_id)
    for folder in ("references", "images", "uploads", "scenes", "audio", "subtitles", "exports"):
        ctx.storage.delete_prefix(f"{folder}/{project_id}")
