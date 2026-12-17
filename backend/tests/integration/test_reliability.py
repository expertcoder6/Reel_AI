"""Failure handling, quota policy, paid approval, recovery and duplicate control."""
import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest

from app.agents.pipeline import Pipeline
from app.container import build_context
from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.repository import InMemoryRepository
from app.providers.avatar.mock import MockAvatar
from app.providers.base import AvatarRequest, Capabilities, ProviderInfo, TaskStatus, VideoRequest
from app.providers.llm.gemini import GeminiLLM
from app.providers.speech.mock import MockSpeech
from app.providers.video.mock import MockVideo
from app.schemas.project import ProjectCreate, SceneUpdate
from app.schemas.records import Asset, Job, JobEvent, ProviderCall, Scene, StoryboardRecord, utcnow
from app.schemas.states import JobStatus as S
from app.services import project_service as svc
from app.services import quota_service


def approve_pending_generation(ctx, job_id):
    job = ctx.repo.get(Job, job_id)
    pending = job.progress_metadata["pending_generation_approval"]
    return svc.approve_generation(ctx, job_id, pending["key"])


class ScriptedVideo(MockVideo):
    def __init__(self, ctx, submit_errors=(), pending=0, billing="free", name="mock_video"):
        super().__init__(ctx.ff, ctx.tmp / "mock")
        self.errors, self.pending = list(submit_errors), pending
        self.info.billing, self.info.name = billing, name

    def submit(self, request):
        if self.errors:
            self.submissions += 1
            raise self.errors.pop(0)
        return super().submit(request)

    def poll(self, task_id):
        if self.pending:
            self.pending -= 1
            return TaskStatus("pending")
        return super().poll(task_id)

    def estimate_credits(self, request):
        return math.ceil(request.duration) * 24


def approved(ctx, video_type="cinematic", provider=None, duration=5):
    if provider:
        ctx.providers._cache["video"] = provider
    project, job = svc.create_project(ctx, ProjectCreate(
        title="t", prompt="p", video_type=video_type, target_duration=duration, resolution="480p"))
    pipe = Pipeline(ctx)
    pipe.drive(job.id)
    svc.approve_storyboard(ctx, project.id)
    return project, job.id, pipe


def test_quota_pauses_without_fallback_and_retry_resumes(ctx, caplog):
    caplog.set_level(logging.INFO)
    video = ScriptedVideo(ctx, [AppError("INSUFFICIENT_CREDITS")])
    project, job_id, pipe = approved(ctx, provider=video)
    job = pipe.drive(job_id)
    assert job.status == S.PAUSED_QUOTA and job.error_code == "INSUFFICIENT_CREDITS"
    assert video.submissions == 1
    assert quota_service.provider_status(ctx, video) == "quota_exhausted"
    assert {c.provider for c in ctx.repo.list(ProviderCall, job_id=job_id)} <= {"mock_llm", "mock_video"}
    assert (
        "status=PAUSED provider=mock_video adapter=ScriptedVideo mode=mock "
        "error_code=INSUFFICIENT_CREDITS"
    ) in caplog.text
    svc.retry_job(ctx, job_id)
    assert pipe.drive(job_id).status == S.COMPLETED


def test_insufficient_credits_pause_without_automatic_resubmission(ctx):
    video = ScriptedVideo(ctx, [AppError("INSUFFICIENT_CREDITS")])
    _, job_id, pipe = approved(ctx, provider=video)

    job = pipe.drive(job_id)

    assert job.status == S.PAUSED_QUOTA
    assert job.error_code == "INSUFFICIENT_CREDITS"
    assert video.submissions == 1
    assert len([call for call in ctx.repo.list(ProviderCall, job_id=job_id)
                if call.operation == "submit" and call.provider == video.info.name]) == 1


@pytest.mark.parametrize("billing", ["paid", ""])
def test_paid_or_unconfirmed_billing_is_blocked_by_default(ctx, billing):
    video = ScriptedVideo(ctx, billing=billing, name="paid_video")
    _, job_id, pipe = approved(ctx, provider=video)
    job = pipe.drive(job_id)
    assert job.status == S.FAILED and job.error_code == "PAID_PROVIDERS_DISABLED"
    assert video.submissions == 0


def test_paid_generation_waits_for_approval(make_ctx):
    ctx = make_ctx(enable_paid_providers=True)
    video = ScriptedVideo(ctx, billing="paid", name="paid_video")
    _, job_id, pipe = approved(ctx, provider=video)
    job = pipe.drive(job_id)
    assert job.status == S.AWAITING_USER_APPROVAL
    assert job.error_code == "GENERATION_APPROVAL_REQUIRED"
    assert video.submissions == 0
    approve_pending_generation(ctx, job_id)
    result = pipe.drive(job_id)
    assert result.status == S.COMPLETED and result.paid_approved and video.submissions == 1


def test_one_job_approval_authorizes_all_magic_hour_scenes(ctx):
    class FreeMagicHourVideo(MockVideo):
        def __init__(self):
            super().__init__(ctx.ff, ctx.tmp / "mock")
            self.info = ProviderInfo("magic_hour", "video", "ltx-2.5", "free",
                                     Capabilities(("text_to_video",), resolutions=("480p",),
                                                  min_duration=1, max_duration=60), verification="mock")
            self.estimates = 0

        def estimate_credits(self, request: VideoRequest):
            self.estimates += 1
            return math.ceil(request.duration) * 24

        def poll(self, task_id: str):
            status = super().poll(task_id)
            source = status.result_path
            with_audio = source.with_name(f"{source.stem}-audio.mp4")
            self.ff.run("-i", str(source), "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000:duration=5",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                        "-shortest", str(with_audio))
            return TaskStatus("succeeded", result_path=with_audio)

    video = FreeMagicHourVideo()
    ctx.providers._cache["video"] = video
    project, job = svc.create_project(ctx, ProjectCreate(
        title="t", prompt="p", target_duration=5, resolution="480p"))
    job_id = job.id
    pipe = Pipeline(ctx)
    assert pipe.drive(job_id).status == S.AWAITING_STORYBOARD_APPROVAL
    board = svc.latest_storyboard(ctx, project.id).content_json
    board["target_duration_seconds"] = 5
    board["scenes"] = [
        {**board["scenes"][0], "scene_number": 1, "scene_type": "cinematic",
         "duration_seconds": 2, "voiceover_text": ""},
        {**board["scenes"][0], "scene_id": str(uuid4()), "scene_number": 2, "scene_type": "cinematic",
         "duration_seconds": 3, "voiceover_text": ""},
    ]
    record = svc.save_storyboard(ctx, project.id, board)
    svc.approve_storyboard(ctx, project.id, record.version)

    job = pipe.drive(job_id)
    assert job.status == S.AWAITING_USER_APPROVAL
    assert job.error_code == "GENERATION_APPROVAL_REQUIRED"
    pending = job.progress_metadata["pending_generation_approval"]
    assert pending["estimated_credits"] == 120
    assert pending["scene_count"] == 2 and len(pending["operations"]) == 2
    assert video.estimates == 2 and video.submissions == 0
    with pytest.raises(AppError, match="cannot bypass approval"):
        svc.retry_job(ctx, job_id)

    approve_pending_generation(ctx, job_id)
    result = pipe.drive(job_id)
    assert result.status == S.COMPLETED, result.error_message
    assert video.estimates == 4 and video.submissions == 2
    scenes = svc.project_scenes(ctx, project.id)
    first_task_id = scenes[0].provider_task_id
    assert first_task_id and scenes[0].status == "COMPLETED"
    assert ctx.repo.get(Scene, scenes[0].id).provider_task_id == first_task_id
    assert [ctx.repo.get(Scene, scene.id).status for scene in scenes] == ["COMPLETED", "COMPLETED"]
    history = ctx.repo.get(Job, job_id).progress_metadata["generation_approval_history"]
    assert len(history) == 1


def test_job_approval_includes_speech_and_reuses_durable_audio(ctx):
    class OfflineSpeech(MockSpeech):
        def __init__(self):
            super().__init__(ctx.ff)
            self.info.name = "elevenlabs"
            self.info.model = "offline-fixture"
            self.info.billing = "free"
            self.calls = 0

        def synthesize(self, text, language, voice_id, out):
            self.calls += 1
            super().synthesize(text, language, voice_id, out)

    speech = OfflineSpeech()
    ctx.providers._cache["speech"] = speech
    project, job_id, pipe = approved(ctx)
    assert pipe.drive(job_id).status == S.AWAITING_USER_APPROVAL
    job = ctx.repo.get(Job, job_id)
    pending = job.progress_metadata["pending_generation_approval"]
    assert any(operation["provider"] == "elevenlabs" and operation["operation"] == "speech"
               for operation in pending["operations"])
    assert not pending["estimated_credits_complete"]
    assert speech.calls == 0

    scene = svc.project_scenes(ctx, project.id)[0]
    approve_pending_generation(ctx, job_id)
    output = ctx.storage.path(f"audio/pending/{scene.id}.{speech.extension}")
    output.parent.mkdir(parents=True, exist_ok=True)
    speech.synthesize(scene.narration_text, "English", "", output)
    ctx.repo.update(Job, job_id, progress_metadata={
        **ctx.repo.get(Job, job_id).progress_metadata,
        "speech_submissions": {scene.id: "submitting"}})

    assert pipe.drive(job_id).status == S.COMPLETED
    assert speech.calls == 1
    assert ctx.repo.list(Asset, scene_id=scene.id, asset_type="narration")



def test_elevenlabs_configuration_disables_magic_hour_native_audio_and_resume_reuses_narration(ctx):
    class OfflineElevenLabs(MockSpeech):
        def __init__(self):
            super().__init__(ctx.ff)
            self.info.name = "elevenlabs"
            self.info.missing = []
            self.calls = 0

        def synthesize(self, text, language, voice_id, out):
            self.calls += 1
            super().synthesize(text, language, voice_id, out)

    class RecordingVideo(MockVideo):
        def __init__(self):
            super().__init__(ctx.ff, ctx.tmp / "magic-hour-mock")
            self.info.name = "magic_hour"
            self.info.model = "ltx-2.5"
            self.requests = []

        def submit(self, request):
            self.requests.append(request)
            return super().submit(request)

    speech, video = OfflineElevenLabs(), RecordingVideo()
    ctx.providers._cache["speech"] = speech
    ctx.providers._cache["video"] = video
    project, job_id, pipe = approved(ctx)
    assert pipe.drive(job_id).status == S.AWAITING_USER_APPROVAL
    approve_pending_generation(ctx, job_id)
    result = pipe.drive(job_id)
    assert result.status == S.COMPLETED, result.error_message
    assert video.requests and all(request.generate_audio is False for request in video.requests)
    assert speech.calls == len(svc.project_scenes(ctx, project.id))

    # Re-driving a completed job is a no-op: no TTS or video request is repeated.
    assert pipe.drive(job_id).status == S.COMPLETED
    assert speech.calls == len(svc.project_scenes(ctx, project.id))
    assert len(video.requests) == len(svc.project_scenes(ctx, project.id))

def test_ambiguous_speech_submission_cannot_be_retried(ctx):
    class TimeoutSpeech(MockSpeech):
        def __init__(self):
            super().__init__(ctx.ff)
            self.info.name = "elevenlabs"
            self.info.billing = "free"
            self.calls = 0

        def synthesize(self, *args):
            self.calls += 1
            raise AppError("PROVIDER_TIMEOUT")

    speech = TimeoutSpeech()
    ctx.providers._cache["speech"] = speech
    _, job_id, pipe = approved(ctx)
    assert pipe.drive(job_id).status == S.AWAITING_USER_APPROVAL
    approve_pending_generation(ctx, job_id)
    job = pipe.drive(job_id)
    assert job.error_code == "SUBMISSION_UNCERTAIN"
    assert job.status == S.FAILED and speech.calls == 1
    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN"):
        svc.retry_job(ctx, job_id)
    assert speech.calls == 1


def test_ambiguous_talking_photo_submission_cannot_be_retried(ctx):
    class TimeoutAvatar(MockAvatar):
        def __init__(self):
            super().__init__(ctx.ff, ctx.tmp / "mock")
            self.info = ProviderInfo("magic_hour", "avatar", "ai-talking-photo", "free",
                                     Capabilities(("talking_photo",), resolutions=("480p",),
                                                  min_duration=0.1, max_duration=300,
                                                  reference_images=True))
            self.calls = 0

        def submit(self, request: AvatarRequest):
            self.calls += 1
            raise AppError("PROVIDER_TIMEOUT")

    avatar = TimeoutAvatar()
    ctx.providers._cache["avatar"] = avatar
    _, job_id, pipe = approved(ctx, video_type="presenter")
    job = pipe.drive(job_id)
    assert job.status == S.AWAITING_USER_APPROVAL
    assert job.progress_metadata["pending_generation_approval"]["resolution"] == "480p"
    assert avatar.calls == 0

    approve_pending_generation(ctx, job_id)
    job = pipe.drive(job_id)
    assert job.status == S.FAILED and job.error_code == "SUBMISSION_UNCERTAIN"
    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN"):
        svc.retry_job(ctx, job_id)
    assert avatar.calls == 1


def test_free_gemini_does_not_require_paid_approval(tmp_path):
    settings = Settings.from_env({
        "LLM_PROVIDER": "gemini",
        "GEMINI_API_KEY": "test-key-not-used",
        "GEMINI_MODEL": "test-model",
        "GEMINI_BILLING": "free",
        "ENABLE_PAID_PROVIDERS": "false",
        "REQUIRE_PAID_GENERATION_APPROVAL": "true",
        "STORAGE_ROOT": str(tmp_path / "storage"),
    })
    ctx = build_context(settings, InMemoryRepository())
    provider = ctx.providers.get("llm")
    job = Job(project_id="test-project")

    assert provider.info.billing == "free"
    assert quota_service.provider_status(ctx, provider) == "available"
    quota_service.authorize(ctx, job, provider)


def test_gemini_transient_failure_history_manual_retry_resumes_script_stage(make_ctx):
    requests = []
    board = {
        "title": "Recovery test",
        "concept": "Test",
        "video_type": "cinematic",
        "language": "English",
        "target_duration_seconds": 12,
        "scenes": [
            {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 6,
             "visual_prompt": "A sunrise over the ocean", "voiceover_text": "The day begins."},
            {"scene_number": 2, "scene_type": "cinematic", "duration_seconds": 6,
             "visual_prompt": "A bright morning sky", "voiceover_text": "A new start."},
        ],
    }

    def handler(request):
        requests.append(request)
        if len(requests) <= 3:
            return httpx.Response(503, headers={"x-goog-request-id": f"temporary-{len(requests)}"},
                                  json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={
            "responseId": "persisted-response-id",
            "modelVersion": "gemini-test-version",
            "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 120,
                              "thoughtsTokenCount": 12, "totalTokenCount": 162},
            "candidates": [{"content": {"parts": [{"text": json.dumps(board)}]}}],
        })

    ctx = make_ctx(
        llm_provider="gemini", gemini_api_key="offline-test-key",
        gemini_model="gemini-3.8-flash", gemini_billing="free", max_provider_retries=2)
    provider = GeminiLLM(ctx.settings, transport=httpx.MockTransport(handler))
    provider.http.sleep = lambda _: None
    provider.http.random_source = lambda: 0.5
    ctx.providers._cache["llm"] = provider
    project, job = svc.create_project(ctx, ProjectCreate(title="Recovery", prompt="A test",
                                                         target_duration=12))
    pipeline = Pipeline(ctx)

    failed = pipeline.drive(job.id)

    assert failed.status == S.FAILED
    assert failed.error_code == "PROVIDER_UNAVAILABLE" and failed.error_retryable
    assert "HTTP 503" in failed.error_message
    failure_event = next(event for event in reversed(ctx.repo.list(JobEvent, job_id=job.id))
                         if event.to_status == S.FAILED)
    assert failure_event.from_status == S.SCRIPT_GENERATING
    assert failure_event.metadata_json["retry_attempts"] == 2
    attempts = failure_event.metadata_json["attempt_diagnostics"]
    assert len(attempts) == 3
    assert all(attempt["http_status"] == 503 for attempt in attempts)
    assert all(attempt["duration_ms"] >= 0 for attempt in attempts)
    assert len({attempt["correlation_id"] for attempt in attempts}) == 1
    failed_call = ctx.repo.list(ProviderCall, job_id=job.id)[-1]
    assert failed_call.request_metadata["correlation_id"] == attempts[0]["correlation_id"]
    assert failed_call.response_metadata["attempt_diagnostics"] == attempts
    assert failed_call.duration_ms >= sum(attempt["duration_ms"] for attempt in attempts)
    assert svc.project_scenes(ctx, project.id) == []
    provider_calls = ctx.repo.list(ProviderCall, job_id=job.id)
    assert all(call.provider == "gemini" and call.operation == "storyboard" for call in provider_calls)
    assert "generation_approval" not in failed.progress_metadata
    assert sum(event.metadata_json.get("retry_status") == "retrying"
               for event in ctx.repo.list(JobEvent, job_id=job.id)) == 2

    retried = svc.retry_job(ctx, job.id)
    assert retried.status == S.SCRIPT_GENERATING
    result = pipeline.drive(job.id)
    assert result.status == S.AWAITING_STORYBOARD_APPROVAL
    assert len(requests) == 4
    assert len(ctx.repo.list(StoryboardRecord, project_id=project.id)) == 1
    # Redelivery after the persisted storyboard checkpoint does not call Gemini again.
    assert pipeline.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    assert len(requests) == 4
    successful_call = ctx.repo.list(ProviderCall, job_id=job.id)[-1]
    assert successful_call.request_metadata["correlation_id"] != attempts[0]["correlation_id"]
    assert successful_call.request_metadata["target_duration_seconds"] == 12
    assert successful_call.request_metadata["planned_scene_count"] == 2
    assert successful_call.request_metadata["prompt_chars"] > 0
    assert successful_call.response_metadata["gemini_diagnostics"]["usage"]["totalTokenCount"] == 162
    assert successful_call.response_metadata["gemini_diagnostics"]["response_id"] == "persisted-response-id"
    assert successful_call.response_metadata["attempt_diagnostics"][-1]["retry_status"] == "succeeded"


def test_gemini_storyboard_checkpoint_survives_worker_failure_without_regeneration(make_ctx, monkeypatch):
    requests = []
    board = {
        "title": "Checkpoint test", "concept": "One scene", "video_type": "cinematic",
        "language": "English", "target_duration_seconds": 5,
        "scenes": [{"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5,
                    "visual_prompt": "A sunrise over the ocean", "voiceover_text": "The day begins."}],
    }

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps(board)}]}}]})

    ctx = make_ctx(llm_provider="gemini", gemini_api_key="offline-test-key",
                   gemini_model="gemini-3.8-flash", gemini_billing="free")
    provider = GeminiLLM(ctx.settings, transport=httpx.MockTransport(handler))
    ctx.providers._cache["llm"] = provider
    project, job = svc.create_project(ctx, ProjectCreate(
        title="Checkpoint", prompt="A test", target_duration=5))
    pipeline = Pipeline(ctx)
    check_limits = svc._check_limits

    def fail_after_checkpoint(*_args, **_kwargs):
        raise AppError("INTERNAL_ERROR")

    monkeypatch.setattr(svc, "_check_limits", fail_after_checkpoint)
    failed = pipeline.drive(job.id)
    assert failed.status == S.FAILED
    assert len(requests) == 1
    assert len(ctx.repo.list(StoryboardRecord, project_id=project.id)) == 1

    monkeypatch.setattr(svc, "_check_limits", check_limits)
    svc.retry_job(ctx, job.id)
    resumed = pipeline.drive(job.id)

    assert resumed.status == S.AWAITING_STORYBOARD_APPROVAL
    assert len(requests) == 1
    assert len(ctx.repo.list(StoryboardRecord, project_id=project.id)) == 1


def awaiting_agnes_trial(make_ctx, submit_errors=(), context=None):
    if context is None:
        ctx = make_ctx(video_provider="agnes", agnes_billing="trial", agnes_api_key="not-used",
                       agnes_video_model="agnes-video-2.5-flash")
        video = ScriptedVideo(ctx, submit_errors, billing="trial", name="agnes")
        video.info.model = "agnes-video-2.5-flash"
        video.info.capabilities = Capabilities(
            ("text_to_video",), aspect_ratios=("16:9",), resolutions=("720p",),
            min_duration=4, max_duration=12)
        ctx.providers._cache["video"] = video
    else:
        ctx = context
        video = ctx.providers.get("video")
        video.errors.extend(submit_errors)
    project, job = svc.create_project(ctx, ProjectCreate(
        title="Trial", prompt="A person speaking to camera", target_duration=4, resolution="720p"))
    pipe = Pipeline(ctx)
    pipe.drive(job.id)
    board = svc.latest_storyboard(ctx, project.id).content_json
    board["target_duration_seconds"] = 4
    board["scenes"] = [{
        "scene_number": 1, "scene_type": "cinematic", "duration_seconds": 4,
        "visual_prompt": "A realistic person speaking to camera in a studio",
        "camera_movement": "slow push-in", "lighting": "soft natural light",
        "environment": "studio", "characters": "one adult person",
        "voiceover_text": "", "audio_instructions": "", "transition": "cut",
    }]
    record = svc.save_storyboard(ctx, project.id, board)
    svc.approve_storyboard(ctx, project.id, record.version)
    job = pipe.drive(job.id)
    assert job.status == S.AWAITING_USER_APPROVAL
    assert job.error_code == "TRIAL_APPROVAL_REQUIRED"
    assert video.submissions == 0
    return ctx, project, job.id, pipe, video


def test_trial_is_blocked_until_explicit_one_job_approval(make_ctx):
    ctx, _, job_id, pipe, video = awaiting_agnes_trial(make_ctx)
    assert video.submissions == 0
    assert quota_service.provider_status(ctx, video) == "trial_approval_required"
    assert svc.approve_agnes_trial(ctx, job_id).status == S.REFERENCE_GENERATING
    assert quota_service.provider_status(ctx, video) == "trial_reserved"
    assert pipe.run_stage(job_id) is None
    assert ctx.repo.get(Job, job_id).status == S.AWAITING_USER_APPROVAL
    assert ctx.repo.get(Job, job_id).error_code == "GENERATION_APPROVAL_REQUIRED"
    assert video.submissions == 0
    approve_pending_generation(ctx, job_id)
    assert pipe.drive(job_id).status == S.COMPLETED
    assert video.submissions == 1
    assert ctx.repo.get_agnes_trial_approval() == {"job_id": job_id, "state": "consumed"}
    assert quota_service.provider_status(ctx, video) == "trial_consumed"


def test_trial_duplicate_approval_and_second_job_are_rejected(make_ctx):
    ctx, _, first_id, _, first_video = awaiting_agnes_trial(make_ctx)
    _, _, second_id, _, second_video = awaiting_agnes_trial(make_ctx, context=ctx)

    svc.approve_agnes_trial(ctx, first_id)
    with pytest.raises(AppError) as duplicate:
        svc.approve_agnes_trial(ctx, first_id)
    assert duplicate.value.code == "CONFLICT"
    with pytest.raises(AppError) as second:
        svc.approve_agnes_trial(ctx, second_id)
    assert second.value.code == "TRIAL_GENERATION_LIMIT_REACHED"
    assert first_video.submissions == second_video.submissions == 0


def test_trial_approval_rejects_non_four_second_job(make_ctx):
    ctx, project, job_id, _, video = awaiting_agnes_trial(make_ctx)
    scene = svc.project_scenes(ctx, project.id)[0]
    ctx.repo.update(Scene, scene.id, duration=5)
    with pytest.raises(AppError) as error:
        svc.approve_agnes_trial(ctx, job_id)
    assert error.value.code == "VALIDATION_ERROR"
    assert ctx.repo.get_agnes_trial_approval() is None
    assert video.submissions == 0


def test_trial_approval_and_consumption_are_atomic_under_concurrency(ctx):
    job_ids = [f"job-{index}" for index in range(12)]
    with ThreadPoolExecutor(max_workers=len(job_ids)) as pool:
        reserved = list(pool.map(ctx.repo.reserve_agnes_trial_approval, job_ids))
    assert sum(reserved) == 1
    approval = ctx.repo.get_agnes_trial_approval()
    assert approval is not None and approval["state"] == "approved"

    with ThreadPoolExecutor(max_workers=12) as pool:
        consumed = list(pool.map(
            ctx.repo.consume_agnes_trial_approval, [approval["job_id"]] * 12))
    assert sum(consumed) == 1
    assert ctx.repo.get_agnes_trial_approval()["state"] == "consumed"


def test_trial_provider_authorization_allows_one_concurrent_call(make_ctx):
    ctx, _, job_id, _, video = awaiting_agnes_trial(make_ctx)
    assert ctx.repo.reserve_agnes_trial_approval(job_id)
    job = ctx.repo.get(Job, job_id)

    def authorize_once(_):
        try:
            quota_service.authorize(ctx, job, video)
            return True
        except AppError:
            return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        allowed = list(pool.map(authorize_once, range(12)))
    assert sum(allowed) == 1
    assert ctx.repo.get_agnes_trial_approval()["state"] == "consumed"


def test_uncertain_submission_cannot_be_retried_or_regenerated(ctx):
    video = ScriptedVideo(ctx, [AppError("PROVIDER_TIMEOUT")])
    project, job_id, pipe = approved(ctx, provider=video)
    job = pipe.drive(job_id)
    scene = svc.project_scenes(ctx, project.id)[0]
    assert job.status == S.FAILED and job.error_code == "SUBMISSION_UNCERTAIN"
    assert job.error_retryable is False
    assert scene.submit_state == "submitting"
    assert video.submissions == 1

    events_before = [event.id for event in ctx.repo.list(JobEvent, job_id=job_id)]
    calls_before = [call.id for call in ctx.repo.list(ProviderCall, job_id=job_id)]
    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN") as error:
        svc.retry_job(ctx, job_id)
    assert error.value.retryable is False
    assert "provider dashboard" in error.value.message
    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN"):
        svc.regenerate_scene(ctx, scene.id)
    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN"):
        svc.update_scene(ctx, scene.id, SceneUpdate(visual_prompt="A safe revised prompt"))

    assert video.submissions == 1
    assert ctx.repo.get(Scene, scene.id).submit_state == "submitting"
    assert [event.id for event in ctx.repo.list(JobEvent, job_id=job_id)] == events_before
    assert [call.id for call in ctx.repo.list(ProviderCall, job_id=job_id)] == calls_before


def test_retry_polls_known_failed_video_task_without_resubmitting(ctx):
    class FailedTaskVideo(ScriptedVideo):
        def poll(self, task_id):
            return TaskStatus("failed", error="generation failed")

    video = FailedTaskVideo(ctx)
    project, job_id, pipe = approved(ctx, provider=video)

    failed = pipe.drive(job_id)
    scene = svc.project_scenes(ctx, project.id)[0]
    task_id = scene.provider_task_id
    assert failed.status == S.FAILED
    assert task_id and scene.submit_state == "submitted"
    assert video.submissions == 1

    svc.retry_job(ctx, job_id)
    retried = pipe.drive(job_id)
    scene = svc.project_scenes(ctx, project.id)[0]
    assert retried.status == S.FAILED
    assert scene.provider_task_id == task_id
    assert video.submissions == 1

def test_uncertain_retry_preserves_existing_provider_task_id(ctx):
    project, job_id, _ = approved(ctx)
    scene = svc.project_scenes(ctx, project.id)[0]
    ctx.repo.update(
        Job, job_id, status=S.FAILED, error_code="SUBMISSION_UNCERTAIN",
        error_message="A provider task may already exist.", error_retryable=False)
    ctx.repo.update(
        Scene, scene.id, status="FAILED", provider_task_id="existing-provider-task",
        submit_state="submitted", submitted_at=utcnow(), error_code="SUBMISSION_UNCERTAIN")
    task_metadata = ctx.repo.get(Scene, scene.id).model_dump(
        include={"provider_task_id", "submit_state", "submitted_at", "attempts"})
    events_before = [event.id for event in ctx.repo.list(JobEvent, job_id=job_id)]

    with pytest.raises(AppError, match="SUBMISSION_UNCERTAIN"):
        svc.retry_job(ctx, job_id)

    assert ctx.repo.get(Scene, scene.id).model_dump(
        include={"provider_task_id", "submit_state", "submitted_at", "attempts"}) == task_metadata
    assert [event.id for event in ctx.repo.list(JobEvent, job_id=job_id)] == events_before


def test_ambiguous_submit_is_not_repeated_automatically(ctx):
    video = ScriptedVideo(ctx, [AppError("PROVIDER_TIMEOUT")])
    _, job_id, pipe = approved(ctx, provider=video)
    job = pipe.drive(job_id)
    assert job.status == S.FAILED and job.error_code == "SUBMISSION_UNCERTAIN"
    assert video.submissions == 1


def test_recovery_polls_existing_task_instead_of_resubmitting(ctx):
    video = ScriptedVideo(ctx, pending=100)
    _, job_id, pipe = approved(ctx, provider=video)
    while ctx.repo.get(Job, job_id).status != S.SCENE_GENERATING:
        pipe.run_stage(job_id)
    assert pipe.run_stage(job_id) is not None  # submitted, now waiting
    assert video.submissions == 1
    scene = svc.project_scenes(ctx, ctx.repo.get(Job, job_id).project_id)[0]
    assert scene.status == "SUBMITTED" and scene.provider_task_id
    assert pipe.run_stage(job_id) is not None  # provider still reports pending
    assert ctx.repo.get(Scene, scene.id).status == "PROCESSING"
    video.pending = 0
    restarted = Pipeline(ctx)  # a "new worker" with only persisted state
    assert restarted.drive(job_id).status == S.COMPLETED
    assert video.submissions == 1


def test_crash_during_submit_is_flagged(ctx):
    video = ScriptedVideo(ctx)
    project, job_id, pipe = approved(ctx, provider=video)
    scene = svc.project_scenes(ctx, project.id)[0]
    ctx.repo.update(Scene, scene.id, submit_state="submitting")
    job = pipe.drive(job_id)
    assert job.error_code == "SUBMISSION_UNCERTAIN" and video.submissions == 0
    assert ctx.repo.get(Scene, scene.id).submit_state == "submitting"


def test_lock_prevents_two_workers(ctx):
    _, job_id, pipe = approved(ctx)
    with pipe.lock(job_id) as first:
        with Pipeline(ctx).lock(job_id) as second:
            assert first and not second


def test_cancel_stops_work(ctx):
    video = ScriptedVideo(ctx)
    _, job_id, pipe = approved(ctx, provider=video)
    svc.cancel_job(ctx, job_id)
    assert pipe.drive(job_id).status == S.CANCELLED and video.submissions == 0
    with pytest.raises(AppError):
        svc.retry_job(ctx, job_id)


def test_double_approval_does_not_duplicate_scenes(ctx):
    project, _, _ = approved(ctx)
    count = len(ctx.repo.list(Scene, project_id=project.id))
    with pytest.raises(AppError):
        svc.approve_storyboard(ctx, project.id)
    assert len(ctx.repo.list(Scene, project_id=project.id)) == count


def test_failed_presenter_is_not_replaced(ctx):
    class Broken(MockAvatar):
        def poll(self, task_id):
            return TaskStatus("failed", error="boom")

    ctx.providers._cache["avatar"] = Broken(ctx.ff, ctx.tmp / "mock")
    project, job_id, pipe = approved(ctx, video_type="presenter")
    job = pipe.drive(job_id)
    assert job.status == S.FAILED and job.error_code == "GENERATION_FAILED"
    assert ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip") == []


def test_presenter_without_image_source_fails_clearly(make_ctx):
    ctx = make_ctx(image_provider="none")
    _, job_id, pipe = approved(ctx, video_type="presenter")
    assert pipe.drive(job_id).error_code == "PRESENTER_IMAGE_REQUIRED"


def test_missing_credentials_fail_before_generation(make_ctx):
    ctx = make_ctx(video_provider="agnes")
    project, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p", target_duration=5))
    pipe = Pipeline(ctx)
    pipe.drive(job.id)
    svc.approve_storyboard(ctx, project.id)
    job = pipe.drive(job.id)
    assert job.error_code == "PROVIDER_NOT_CONFIGURED" and "AGNES_API_KEY" in job.error_message


def test_unsupported_resolution_rejected_up_front(make_ctx):
    ctx = make_ctx(video_provider="agnes")
    with pytest.raises(AppError) as error:
        svc.create_project(ctx, ProjectCreate(title="t", prompt="p", resolution="1080p"))
    assert error.value.code == "UNSUPPORTED_CAPABILITY"


def test_speech_failure_keeps_finished_scene_clips(ctx):
    class Failing(MockSpeech):
        def synthesize(self, *args):
            raise AppError("INVALID_API_KEY")

    ctx.providers._cache["speech"] = Failing(ctx.ff)
    project, job_id, pipe = approved(ctx)
    assert pipe.drive(job_id).error_code == "INVALID_API_KEY"
    assert ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip")
