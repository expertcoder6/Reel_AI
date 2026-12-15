"""Prompt -> script -> storyboard -> approval -> scenes -> audio -> composition -> MP4."""
import json
import logging
from pathlib import Path

import httpx
import pytest

from app.agents.pipeline import Pipeline
from app.media.composer import CompositionOptions, SceneInput
from app.providers.avatar.mock import MockAvatar
from app.providers.base import (
    AvatarRequest,
    Capabilities,
    ProviderInfo,
    TaskStatus,
    VideoProvider,
    VideoRequest,
)
from app.providers.http import download
from app.providers.speech.elevenlabs import ElevenLabsSpeech
from app.providers.video.magic_hour import MagicHourVideo
from app.schemas.project import ProjectCreate, SceneUpdate
from app.schemas.records import Asset, Job, JobEvent, ProviderCall
from app.schemas.states import JobStatus as S
from app.services import project_service as svc


def approve_pending_generation(ctx, job_id):
    job = ctx.repo.get(Job, job_id)
    pending = job.progress_metadata["pending_generation_approval"]
    return svc.approve_generation(ctx, job_id, pending["key"])


def make(ctx, **kw):
    data = {"title": "Coffee", "prompt": "A morning coffee advert", "video_type": "mixed",
            "target_duration": 10, "resolution": "480p", **kw}
    return svc.create_project(ctx, ProjectCreate(**data))


def run_to_completion(ctx, **kw):
    project, job = make(ctx, **kw)
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    assert ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip") == []
    svc.approve_storyboard(ctx, project.id)
    return project, pipe.drive(job.id), pipe


@pytest.mark.parametrize("video_type,aspect", [("mixed", "16:9"), ("cinematic", "9:16"), ("presenter", "1:1")])
def test_full_mock_workflow_produces_playable_mp4(ctx, video_type, aspect):
    project, job, _ = run_to_completion(ctx, video_type=video_type, aspect_ratio=aspect)
    assert job.status == S.COMPLETED, job.error_message
    final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
    path = ctx.storage.path(final.storage_key)
    info = ctx.ff.probe(path)
    ctx.ff.verify_decodes(path)
    assert info.video_codec == "h264" and info.audio_codec == "aac"
    assert {"16:9": (854, 480), "9:16": (480, 854), "1:1": (480, 480)}[aspect] == (info.width, info.height)
    # Presenter scenes last as long as their speech; cinematic scenes at least their planned length.
    expected = 0.0
    for scene in svc.project_scenes(ctx, project.id):
        audio = ctx.repo.list(Asset, scene_id=scene.id, asset_type="narration")[-1].duration
        expected += audio if scene.scene_type == "presenter" else max(scene.duration, audio + 0.3)
    assert info.duration == pytest.approx(expected, abs=0.6)
    assert final.metadata_json["validated"] is True
    assert all(asset.metadata_json["model"] == "mock" for asset in
               ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip"))
    kinds = {a.asset_type for a in ctx.repo.list(Asset, project_id=project.id)}
    assert {"scene_clip", "narration", "subtitles", "storyboard", "metadata"} <= kinds
    states = [e.to_status for e in ctx.repo.list(JobEvent, job_id=job.id)]
    assert S.COMPOSING in states and states[-1] == S.COMPLETED


def test_uploaded_music_is_mixed_and_no_subtitles_option(ctx, tmp_path):
    from app.services.asset_service import save_upload

    tone = tmp_path / "tone.wav"
    ctx.ff.run("-f", "lavfi", "-i", "sine=frequency=200:duration=2", str(tone))
    project, job = make(ctx, video_type="cinematic", subtitles=False, start=False)
    save_upload(ctx, project.id, "music", tone.read_bytes(), rights_confirmed=True)
    svc.generate_script(ctx, project.id)
    pipe = Pipeline(ctx)
    pipe.drive(job.id)
    svc.approve_storyboard(ctx, project.id)
    job = pipe.drive(job.id)
    assert job.status == S.COMPLETED, job.error_message
    assert ctx.repo.list(Asset, project_id=project.id, asset_type="subtitles") == []


def test_regenerate_and_edit_scene_only_redoes_that_scene(ctx):
    project, job, pipe = run_to_completion(ctx)
    scenes = svc.project_scenes(ctx, project.id)
    before = len(ctx.repo.list(ProviderCall, job_id=job.id))
    svc.update_scene(ctx, scenes[0].id, SceneUpdate(visual_prompt="A different opening shot"))
    svc.regenerate_scene(ctx, scenes[0].id)
    job = pipe.drive(job.id)
    assert job.status == S.COMPLETED, job.error_message
    new_calls = ctx.repo.list(ProviderCall, job_id=job.id)[before:]
    assert [c.operation for c in new_calls] == ["submit"]
    assert len(ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")) == 2


def test_character_sheet_reaches_video_provider_prompt(ctx, caplog):
    caplog.set_level(logging.INFO)
    project, job = make(ctx, video_type="cinematic", target_duration=5, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    board = svc.latest_storyboard(ctx, project.id).content_json
    board["character_sheet"] = "Barista in her 30s with dark curly hair and a green apron"
    svc.save_storyboard(ctx, project.id, board)

    video = ctx.providers.get("video")
    original_submit = video.submit
    submitted = []

    def record_submit(request):
        submitted.append(request)
        return original_submit(request)

    video.submit = record_submit
    svc.approve_storyboard(ctx, project.id)
    assert pipe.drive(job.id).status == S.COMPLETED
    assert submitted and all("Barista in her 30s" in request.prompt for request in submitted)
    assert "status=SUBMITTED provider=mock_video adapter=MockVideo mode=mock" in caplog.text
    assert "status=COMPLETED provider=mock_video adapter=MockVideo mode=mock" in caplog.text


def test_provider_result_url_is_downloaded_probed_and_composed(ctx, tmp_path):
    source = tmp_path / "provider-clip.mp4"
    ctx.ff.run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=4",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source))
    source_bytes = source.read_bytes()

    class URLVideo(VideoProvider):
        def __init__(self):
            self.info = ProviderInfo(
                "agnes", "video", "agnes-video-2.5-flash", "free",
                Capabilities(("text_to_video",), resolutions=("720p",), min_duration=4, max_duration=12),
                verification="simulated URL transport")
            self.requests = []

        def submit(self, request):
            self.requests.append(request)
            return "simulated-video-id"

        def poll(self, task_id):
            assert task_id == "simulated-video-id"
            return TaskStatus("succeeded", result_url="https://cdn.example.test/video.mp4")

    video = URLVideo()
    ctx.providers._cache["video"] = video
    requested_urls = []

    def handler(request):
        requested_urls.append(str(request.url))
        return httpx.Response(200, content=source_bytes)

    def test_download(url, out, max_bytes):
        download(url, out, max_bytes, transport=httpx.MockTransport(handler), check_url=lambda _: None)

    ctx.download = test_download
    project, job = svc.create_project(ctx, ProjectCreate(
        title="Provider clip", prompt="A moving test scene", video_type="cinematic",
        target_duration=4, resolution="720p"))
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    storyboard = svc.latest_storyboard(ctx, project.id).content_json
    storyboard["scenes"] = storyboard["scenes"][:1]
    storyboard["scenes"][0]["scene_type"] = "cinematic"
    storyboard["scenes"][0]["duration_seconds"] = 4
    svc.save_storyboard(ctx, project.id, storyboard)
    svc.approve_storyboard(ctx, project.id)
    assert pipe.drive(job.id).error_code == "GENERATION_APPROVAL_REQUIRED"
    approve_pending_generation(ctx, job.id)
    result = pipe.drive(job.id)

    assert result.status == S.COMPLETED, result.error_message
    assert len(video.requests) == 1 and video.requests[0].duration == 4
    assert requested_urls == ["https://cdn.example.test/video.mp4"]
    clip = ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip")[0]
    assert clip.provider == "agnes" and (clip.width, clip.height) == (320, 180)
    assert clip.metadata_json["verification"] == "simulated URL transport"
    final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
    ctx.ff.verify_decodes(ctx.storage.path(final.storage_key))


def test_job_approval_submits_all_magic_hour_scenes_and_recovers_without_duplicates(ctx, tmp_path):
    source = tmp_path / "magic-hour-result.mp4"
    ctx.ff.run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=5",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source))
    result_bytes = source.read_bytes()
    requests = []
    task_ids = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/v1/estimate/video":
            return httpx.Response(200, json={"estimated_credits": 25})
        if request.url.path == "/v1/text-to-video":
            assert request.headers["Idempotency-Key"]
            payload = json.loads(request.content)
            assert payload["model"] == "ltx-2.5" and payload["resolution"] == "480p"
            task_id = f"task-{len(task_ids) + 1}"
            task_ids.append(task_id)
            return httpx.Response(200, json={"id": task_id})
        if request.url.path.startswith("/v1/video-projects/"):
            task_id = request.url.path.rsplit("/", 1)[-1]
            assert task_id in task_ids
            return httpx.Response(200, json={
                "status": "complete", "credits_charged": 25,
                "downloads": [{"url": f"https://cdn.example.test/{task_id}.mp4"}],
            })
        raise AssertionError(f"Unexpected Magic Hour request: {request.method} {request.url.path}")

    provider_settings = type(ctx.settings)(
        magic_hour_api_key="offline-test-key", magic_hour_billing="free", max_provider_retries=0)
    video = MagicHourVideo(provider_settings, transport=httpx.MockTransport(handler))
    video.info.verification = "mock"
    ctx.providers._cache["video"] = video

    downloaded = []

    def download_result(url, out, max_bytes):
        downloaded.append(url)
        out.write_bytes(result_bytes)

    ctx.download = download_result
    project, job = make(ctx, video_type="cinematic", target_duration=10, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    svc.approve_storyboard(ctx, project.id)

    job = pipe.drive(job.id)
    pending = job.progress_metadata["pending_generation_approval"]
    assert job.error_code == "GENERATION_APPROVAL_REQUIRED"
    assert pending["scope"] == "job" and pending["scene_count"] == 2
    assert pending["estimated_credits"] == 50 and pending["estimated_credits_complete"]
    assert len(pending["operations"]) == 2
    assert task_ids == []

    approve_pending_generation(ctx, job.id)
    assert pipe.drive(job.id, max_steps=1).status == S.SCENE_GENERATING
    assert pipe.drive(job.id, max_steps=1).status == S.SCENE_GENERATING
    assert len(task_ids) == 1

    # A fresh pipeline instance models a worker restart after the first provider submission.
    result = Pipeline(ctx).drive(job.id)
    assert result.status == S.COMPLETED, result.error_message
    assert len(task_ids) == 2
    assert len([r for r in requests if r.method == "POST"
                and r.url.path == "/v1/text-to-video"]) == 2
    assert len(downloaded) == 2
    assert all(scene.status == "COMPLETED" for scene in svc.project_scenes(ctx, project.id))
    assert all(scene.status != "AWAITING_APPROVAL" for scene in svc.project_scenes(ctx, project.id))
    approval = result.progress_metadata["generation_approval"]
    assert len(approval["operations"]) == 2
    assert approval["approved_budget_credits"] == 50
    assert len(result.progress_metadata["generation_approval_history"]) == 1
    final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
    assert final.metadata_json["validated"] is True
    ctx.ff.verify_decodes(ctx.storage.path(final.storage_key))


def test_higher_provider_estimate_requires_fresh_job_approval_before_submit(ctx):
    class ChangingEstimateVideo(VideoProvider):
        def __init__(self):
            self.info = ProviderInfo(
                "magic_hour", "video", "ltx-2.5", "free",
                Capabilities(("text_to_video",), resolutions=("480p",), min_duration=1, max_duration=60))
            self.estimate_calls = 0
            self.submissions = 0

        def estimate_credits(self, request):
            self.estimate_calls += 1
            return 20 if self.estimate_calls == 1 else 30

        def submit(self, request):
            self.submissions += 1
            return "task-after-approval"

        def poll(self, task_id):
            return TaskStatus("pending")

    video = ChangingEstimateVideo()
    ctx.providers._cache["video"] = video
    project, job = make(ctx, video_type="cinematic", target_duration=4, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    svc.approve_storyboard(ctx, project.id)

    pending = pipe.drive(job.id)
    assert pending.status == S.AWAITING_USER_APPROVAL
    assert pending.progress_metadata["pending_generation_approval"]["estimated_credits"] == 20
    approve_pending_generation(ctx, job.id)
    increased = pipe.drive(job.id)

    assert increased.status == S.AWAITING_USER_APPROVAL
    assert increased.progress_metadata["pending_generation_approval"]["estimated_credits"] == 30
    assert video.submissions == 0
    assert svc.project_scenes(ctx, project.id)[0].status == "PENDING"

    approve_pending_generation(ctx, job.id)
    pipe.drive(job.id, max_steps=1)
    pipe.drive(job.id, max_steps=1)
    assert video.submissions == 1


def test_paid_provider_without_estimate_fails_closed(ctx):
    class UnestimatedPaidVideo(VideoProvider):
        def __init__(self):
            self.info = ProviderInfo(
                "magic_hour", "video", "ltx-2.5", "paid",
                Capabilities(("text_to_video",), resolutions=("480p",), min_duration=1, max_duration=60))
            self.submissions = 0

        def submit(self, request):
            self.submissions += 1
            return "must-not-submit"

        def poll(self, task_id):
            return TaskStatus("pending")

    ctx.settings = ctx.settings.model_copy(update={"enable_paid_providers": True})
    video = UnestimatedPaidVideo()
    ctx.providers._cache["video"] = video
    project, job = make(ctx, video_type="cinematic", target_duration=4, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    svc.approve_storyboard(ctx, project.id)

    result = pipe.drive(job.id)

    assert result.status == S.FAILED
    assert result.error_code == "GENERATION_COST_UNKNOWN", \
        ctx.repo.list(JobEvent, job_id=job.id)[-1].metadata_json
    assert result.progress_metadata.get("pending_generation_approval") is None
    assert video.submissions == 0


def test_magic_hour_cinematic_audio_survives_voice_and_ffmpeg_composition(ctx, tmp_path):
    source = tmp_path / "cinematic-with-audio.mp4"
    ctx.ff.run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=4",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source))

    class AudioVideo(VideoProvider):
        def __init__(self):
            self.info = ProviderInfo(
                "magic_hour", "video", "ltx-2.5", "free",
                Capabilities(("text_to_video",), resolutions=("480p",), min_duration=1, max_duration=60),
                verification="offline cinematic audio fixture")

        def submit(self, request: VideoRequest) -> str:
            return "audio-video-task"

        def poll(self, task_id: str) -> TaskStatus:
            assert task_id == "audio-video-task"
            return TaskStatus("succeeded", result_path=source)

    ctx.providers._cache["video"] = AudioVideo()
    project, job = make(ctx, video_type="cinematic", target_duration=4, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    storyboard = svc.latest_storyboard(ctx, project.id).content_json
    storyboard["scenes"] = storyboard["scenes"][:1]
    storyboard["scenes"][0].update(scene_type="cinematic", duration_seconds=4)
    svc.save_storyboard(ctx, project.id, storyboard)
    svc.approve_storyboard(ctx, project.id)
    assert pipe.drive(job.id).error_code == "GENERATION_APPROVAL_REQUIRED"
    approve_pending_generation(ctx, job.id)
    result = pipe.drive(job.id)

    assert result.status == S.COMPLETED, result.error_message
    clip = ctx.repo.list(Asset, project_id=project.id, asset_type="scene_clip")[0]
    final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
    assert clip.provider == "magic_hour" and ctx.ff.probe(ctx.storage.path(clip.storage_key)).has_audio
    final_info = ctx.ff.probe(ctx.storage.path(final.storage_key))
    assert final_info.has_video and final_info.has_audio
    ctx.ff.verify_decodes(ctx.storage.path(final.storage_key))


def test_presenter_uses_elevenlabs_audio_in_480p_talking_photo_and_saves_audio(ctx, tmp_path):
    speech_source = tmp_path / "voice.mp3"
    ctx.ff.run("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100:duration=2",
               "-codec:a", "libmp3lame", "-q:a", "6", str(speech_source))
    speech_settings = type(ctx.settings)(
        elevenlabs_api_key="offline-test-key", elevenlabs_voice_id="voice1", elevenlabs_billing="free",
        max_provider_retries=0)
    speech_requests = []

    def speech_handler(request):
        speech_requests.append(request)
        return httpx.Response(200, content=speech_source.read_bytes())

    ctx.providers._cache["speech"] = ElevenLabsSpeech(
        speech_settings, transport=httpx.MockTransport(speech_handler))

    class RecordedTalkingPhoto(MockAvatar):
        def __init__(self):
            super().__init__(ctx.ff, ctx.tmp / "mock")
            self.info = ProviderInfo(
                "magic_hour", "avatar", "ai-talking-photo", "free",
                Capabilities(("talking_photo",), resolutions=("480p",), min_duration=0.1,
                             max_duration=300, reference_images=True), verification="mock")
            self.requests: list[AvatarRequest] = []

        def submit(self, request: AvatarRequest) -> str:
            self.requests.append(request)
            return super().submit(request)

    avatar = RecordedTalkingPhoto()
    ctx.providers._cache["avatar"] = avatar
    project, job = make(ctx, video_type="presenter", target_duration=5, resolution="480p")
    pipe = Pipeline(ctx)
    assert pipe.drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    svc.approve_storyboard(ctx, project.id)

    job = pipe.drive(job.id)
    assert job.error_code == "GENERATION_APPROVAL_REQUIRED"
    pending = job.progress_metadata["pending_generation_approval"]
    planned = {(entry["provider"], entry["operation"]) for entry in pending["operations"]}
    assert ("elevenlabs", "speech") in planned
    assert ("magic_hour", "talking_photo") in planned
    approve_pending_generation(ctx, job.id)
    job = pipe.drive(job.id)

    assert job.status == S.COMPLETED, job.error_message
    assert len(speech_requests) == 1
    assert speech_requests[0].url.path == "/v1/text-to-speech/voice1"
    assert len(avatar.requests) == 1 and avatar.requests[0].resolution == "480p"
    assert ctx.ff.probe(avatar.requests[0].audio).has_audio
    final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
    final_info = ctx.ff.probe(ctx.storage.path(final.storage_key))
    assert final_info.has_video and final_info.has_audio and final.metadata_json["validated"]
    ctx.ff.verify_decodes(ctx.storage.path(final.storage_key))


def test_composer_mixes_provider_audio_with_narration_and_music(ctx, tmp_path):
    def tone(path: Path, frequency: int):
        ctx.ff.run("-f", "lavfi", "-i", f"sine=frequency={frequency}:duration=2",
                   "-c:a", "aac", str(path))

    clip = tmp_path / "talking-photo.mp4"
    voice, music = tmp_path / "voice.m4a", tmp_path / "music.m4a"
    ctx.ff.run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=2",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip))
    tone(voice, 880)
    tone(music, 220)
    output = tmp_path / "presenter-final.mp4"
    work = tmp_path / "presenter-work"

    ctx.composer.compose(
        [SceneInput(clip=clip, duration=2, narration=voice, keep_clip_audio=True)],
        output, work, CompositionOptions(320, 180, music=music, subtitles=False))
    info = ctx.ff.probe(output)
    assert info.has_video and info.has_audio and info.audio_codec == "aac"
    ctx.ff.verify_decodes(output)


def test_auto_approve_and_idempotent_create(ctx):
    data = ProjectCreate(title="A", prompt="b", target_duration=5, resolution="480p", auto_approve=True)
    first, job = svc.create_project(ctx, data, "key-1")
    again, _ = svc.create_project(ctx, data, "key-1")
    assert first.id == again.id
    assert Pipeline(ctx).drive(job.id).status == S.COMPLETED
