import pytest
from kombu.exceptions import OperationalError

from app.api import deps
from app.core.exceptions import AppError
from app.schemas.project import ProjectCreate
from app.schemas.records import Job, Project, Scene, StoryboardRecord
from app.schemas.states import JobStatus as S
from app.services import project_service as svc
from app.tasks import generation_tasks


def test_dispatch_failure_is_persisted_and_can_be_retried(ctx, monkeypatch):
    _, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p"))
    ctx.repo.update(Job, job.id, status=S.QUEUED)
    monkeypatch.setattr(generation_tasks, "get_context", lambda: ctx)

    def reject(*args, **kwargs):
        raise OperationalError("redis unavailable")

    monkeypatch.setattr(generation_tasks.advance_job, "apply_async", reject)
    with pytest.raises(OperationalError):
        generation_tasks.dispatch(job.id)
    failed = ctx.repo.get(Job, job.id)
    assert failed.progress_metadata["queue_dispatch_pending"] is True
    failed_token = failed.progress_metadata["task_token"]

    enqueued = []
    monkeypatch.setattr(
        generation_tasks.advance_job, "apply_async",
        lambda **kwargs: enqueued.append(kwargs))
    generation_tasks.dispatch(job.id)

    resumed = ctx.repo.get(Job, job.id)
    assert resumed.progress_metadata["queue_dispatch_pending"] is False
    assert resumed.progress_metadata["task_token"] != failed_token
    assert len(enqueued) == 1


def test_enqueue_reports_broker_unavailability(monkeypatch):
    def reject(job_id):
        raise OperationalError("redis unavailable")

    monkeypatch.setattr(generation_tasks, "dispatch", reject)
    with pytest.raises(AppError) as error:
        deps.enqueue("job")
    assert error.value.code == "QUEUE_UNAVAILABLE"



@pytest.mark.parametrize("missing", [[], ["ELEVENLABS_API_KEY"]])
def test_elevenlabs_configuration_disables_magic_hour_native_audio_request(ctx, missing):
    from app.agents.pipeline import Pipeline
    from app.schemas.records import Project, Scene

    project = Project(title="p", prompt="p", aspect_ratio="9:16", resolution="480p")
    scene = Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                  scene_type="cinematic", duration=5, visual_prompt="A speaker",
                  narration_text="Hello there")
    speech = ctx.providers.get("speech")
    speech.info.name = "elevenlabs"
    speech.info.missing = missing
    request, fingerprint = Pipeline(ctx)._video_request(
        project, scene, ctx.providers.get("video"), "")
    assert request.generate_audio is False
    assert fingerprint


def test_lip_sync_is_not_planned_by_default(ctx):
    from app.agents.pipeline import Pipeline
    from app.core.exceptions import AppError
    from app.providers.base import Capabilities

    project = Project(title="p", prompt="p", aspect_ratio="9:16", resolution="480p")
    job = ctx.repo.add(Job(project_id=project.id))
    scene = Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                  scene_type="cinematic", duration=5, visual_prompt="A speaker",
                  narration_text="Hello there", provider_task_id="existing-video-task")
    video = ctx.providers.get("video")
    speech = ctx.providers.get("speech")
    speech.info.name, speech.info.billing, speech.info.missing = "elevenlabs", "free", []
    avatar = ctx.providers.get("avatar")
    avatar.info.name, avatar.info.capabilities = "magic_hour", Capabilities(("lip_sync",))

    with pytest.raises(AppError) as error:
        Pipeline(ctx)._prepare_generation_approval(
            job, project, [scene], [scene], "",
            {"video": video, "speech": speech, "avatar": avatar}, False)

    operations = error.value.details["generation"]["operations"]
    assert [(operation["provider"], operation["operation"]) for operation in operations] == [
        ("elevenlabs", "speech")]


def test_speech_operation_identity_is_stable_on_resume_and_fresh_on_regeneration():
    from app.agents.pipeline import Pipeline

    scene = Scene(project_id="project", storyboard_id="board", scene_number=1,
                  scene_type="cinematic", duration=5, visual_prompt="person speaking")
    assert Pipeline._operation_attempt(scene, "speech") == 1
    scene.provider_task_id = "video-attempt-1"
    scene.attempts = 1
    assert Pipeline._operation_attempt(scene, "speech") == 1
    scene.provider_task_id = None  # explicit scene reset; next generation is attempt two
    assert Pipeline._operation_attempt(scene, "speech") == 2


def test_only_explicit_visible_speaking_scenes_add_lip_sync_to_approval(ctx):
    from app.agents.pipeline import Pipeline
    from app.core.exceptions import AppError
    from app.providers.base import Capabilities

    ctx.settings = ctx.settings.model_copy(update={"enable_magic_hour_lip_sync": True,
                                                  "enable_paid_providers": True})
    project = Project(title="p", prompt="p", aspect_ratio="9:16", resolution="480p")
    job = ctx.repo.add(Job(project_id=project.id))
    scene = Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                  scene_type="cinematic", duration=5, visual_prompt="A person speaks",
                  narration_text="Hello there", speaker_visible=True, lip_sync_required=True,
                  provider_task_id="existing-video-task")
    video, speech, avatar = (ctx.providers.get(kind) for kind in ("video", "speech", "avatar"))
    speech.info.name, speech.info.billing, speech.info.missing = "elevenlabs", "free", []
    avatar.info.name, avatar.info.billing = "magic_hour", "paid"
    avatar.info.capabilities = Capabilities(("lip_sync",))
    avatar.info.missing = []
    avatar.estimate_lip_sync_credits = lambda duration: int(duration * 12)

    with pytest.raises(AppError) as error:
        Pipeline(ctx)._prepare_generation_approval(
            job, project, [scene], [scene], "", {"video": video, "speech": speech, "avatar": avatar}, False)

    operations = error.value.details["generation"]["operations"]
    assert [(entry["provider"], entry["operation"]) for entry in operations] == [
        ("elevenlabs", "speech"), ("magic_hour", "lip_sync")]
    assert next(entry for entry in operations if entry["operation"] == "lip_sync")["estimated_credits"] == 60


def test_unknown_costs_keep_known_subtotal_but_make_job_total_unknown(ctx):
    from app.agents.pipeline import Pipeline

    project = Project(title="p", prompt="p", target_duration=30)
    job = Job(project_id=project.id)
    scene = Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                  scene_type="cinematic", duration=30, visual_prompt="A scene")
    operations = [
        {"operation_id": "video:1", "provider": "magic_hour", "model": "ltx-2.5",
         "operation": "video", "scene_number": 1, "estimated_credits": 768},
        {"operation_id": "speech:1", "provider": "elevenlabs", "model": "tts",
         "operation": "speech", "scene_number": 1, "estimated_credits": None},
    ]

    approval = Pipeline(ctx)._pending_generation(job, project, [scene], operations)

    assert approval["estimated_credits"] is None
    assert approval["estimated_credits_known_subtotal"] == 768
    assert approval["estimated_credits_complete"] is False
    assert approval["unestimated_operations"] == [
        {"provider": "elevenlabs", "operation": "speech", "scene_number": 1}]


def test_approving_incomplete_estimates_does_not_create_zero_credit_budget(ctx):
    project = ctx.repo.add(Project(title="p", prompt="p", target_duration=30))
    operations = [
        {"operation_id": "video:1", "provider": "magic_hour", "model": "ltx-2.5",
         "operation": "video", "scene_id": "scene-1", "scene_number": 1,
         "billing": "free", "estimated_credits": 768},
        {"operation_id": "speech:1", "provider": "elevenlabs", "model": "tts",
         "operation": "speech", "scene_id": "scene-1", "scene_number": 1,
         "billing": "free", "estimated_credits": None},
    ]
    job = ctx.repo.add(Job(
        project_id=project.id, status=S.AWAITING_USER_APPROVAL,
        error_code="GENERATION_APPROVAL_REQUIRED",
        progress_metadata={"pending_generation_approval": {
            "key": "approval-key", "new_operations": operations,
            "operations": operations, "estimated_credits": None,
            "estimated_credits_known_subtotal": 768, "estimated_credits_complete": False,
            "provider_models": [], "total_duration_seconds": 30,
            "scene_count": 4, "resolution": "480p", "unestimated_operations": []}}))

    svc.approve_generation(ctx, job.id, "approval-key")

    approval = ctx.repo.get(Job, job.id).progress_metadata["generation_approval"]
    assert approval["approved_budget_credits"] is None
    assert approval["estimated_credits_known_subtotal"] == 768
    assert approval["estimated_credits_complete"] is False


def test_regenerating_scene_archives_and_clears_lip_sync_task_and_review(ctx):
    project = ctx.repo.add(Project(title="p", prompt="p"))
    scene = ctx.repo.add(Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                               scene_type="cinematic", duration=5, visual_prompt="speaker"))
    job = ctx.repo.add(Job(project_id=project.id, progress_metadata={
        "lip_sync_tasks": {scene.id: {"state": "completed", "task_id": "paid-task"}},
        "lip_sync_review_approved": True,
    }))

    svc._reset_scene(ctx, scene, drop_narration=False)

    metadata = ctx.repo.get(Job, job.id).progress_metadata
    assert metadata["lip_sync_tasks"] == {}
    assert "lip_sync_review_approved" not in metadata
    assert metadata["lip_sync_task_history"][0]["task_id"] == "paid-task"


def test_lip_sync_review_requires_output_linked_to_exact_inputs(ctx):
    from app.schemas.records import Asset

    project = ctx.repo.add(Project(title="p", prompt="p"))
    job = ctx.repo.add(Job(project_id=project.id, status=S.AWAITING_LIP_SYNC_REVIEW))
    board = ctx.repo.add(StoryboardRecord(project_id=project.id, version=1,
                                          content_json={}, approved_at=job.created_at))
    scene = ctx.repo.add(Scene(project_id=project.id, storyboard_id="board", scene_number=1,
                               scene_type="cinematic", duration=5, visual_prompt="speaker",
                               narration_text="Exact dialogue", speaker_visible=True,
                               lip_sync_required=True))
    scene = ctx.repo.update(Scene, scene.id, storyboard_id=board.id)
    narration = ctx.repo.add(Asset(project_id=project.id, scene_id=scene.id, asset_type="narration",
                                   storage_key="a", file_name="a.mp3", mime_type="audio/mpeg"))
    video = ctx.repo.add(Asset(project_id=project.id, scene_id=scene.id, asset_type="scene_clip",
                               storage_key="v", file_name="v.mp4", mime_type="video/mp4"))
    ctx.repo.add(Asset(project_id=project.id, scene_id=scene.id, asset_type="lip_sync_video",
                       storage_key="out", file_name="out.mp4", mime_type="video/mp4",
                       metadata_json={"speech_asset_id": narration.id, "video_asset_id": video.id,
                                      "final_audio_source": "canonical_narration_asset",
                                      "lip_sync_quality_verified": False}))

    approved = svc.approve_lip_sync_review(ctx, job.id)

    assert approved.status == S.LIP_SYNC_GENERATING
    assert approved.progress_metadata["lip_sync_review_approved"] is True
