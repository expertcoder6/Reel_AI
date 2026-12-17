"""Registry, capabilities, quota view, settings, storyboard editing, deletion."""
import pytest

from app.agents.pipeline import Pipeline
from app.core.exceptions import AppError
from app.providers.base import Capabilities
from app.schemas.project import ProjectCreate, SettingsUpdate
from app.schemas.records import Asset, Job, Project, ProviderCall, Scene
from app.schemas.states import JobStatus as S
from app.services import project_service as svc
from app.services.provider_service import capabilities, describe_all
from app.services.settings_service import read_settings, write_settings


def awaiting(ctx, **kw):
    data = {"title": "t", "prompt": "p", "target_duration": 10, "resolution": "480p", **kw}
    project, job = svc.create_project(ctx, ProjectCreate(**data))
    pipe = Pipeline(ctx)
    pipe.drive(job.id)
    return project, job.id, pipe


def test_registry_reports_status_without_leaking_secrets(make_ctx):
    ctx = make_ctx(video_provider="agnes", agnes_api_key="top-secret", image_provider="none")
    rows = {r["kind"]: r for r in describe_all(ctx)}
    assert rows["video"]["status"] == "not_configured" and "AGNES_VIDEO_MODEL" in rows["video"]["missing"]
    assert rows["image"]["status"] == "unsupported" and rows["llm"]["status"] == "available"
    assert "top-secret" not in str(rows)
    assert capabilities(ctx)["resolutions"]["cinematic"] == ["720p"]


def test_provider_verification_reports_history_without_claiming_current_credentials(make_ctx):
    ctx = make_ctx(llm_provider="gemini", gemini_api_key="k", gemini_model="gemini-test")
    ctx.repo.add(ProviderCall(job_id="job", provider="gemini", operation="storyboard", status="succeeded"))

    row = {r["kind"]: r for r in describe_all(ctx)}["llm"]
    assert "Last recorded call: storyboard succeeded" in row["verification"]
    assert "historical; does not validate current credentials" in row["verification"]


def test_configured_but_unconfirmed_billing_shows_disabled(make_ctx):
    ctx = make_ctx(video_provider="agnes", agnes_api_key="k", agnes_video_model="agnes-video-2.5-flash")
    assert {r["kind"]: r["status"] for r in describe_all(ctx)}["video"] == "disabled"


def test_unknown_provider_name_is_an_error(make_ctx):
    with pytest.raises(AppError):
        make_ctx(video_provider="nope").providers.get("video")


def test_storyboard_scene_ids_are_persisted_as_scene_asset_ids(ctx):
    project, _job_id, _pipeline = awaiting(ctx, video_type="cinematic")
    board = svc.latest_storyboard(ctx, project.id)
    expected_id = board.content_json["scenes"][0]["scene_id"]

    svc.approve_storyboard(ctx, project.id, board.version)

    assert svc.project_scenes(ctx, project.id)[0].id == expected_id


def _mark_lip_sync_required(ctx, project, job_id):
    board = svc.latest_storyboard(ctx, project.id)
    content = board.content_json
    content["scenes"][0].update(lip_sync_required=True, speaker_visible=True,
                                voiceover_text="", spoken_dialogue_text="Hello, welcome to the show.")
    return svc.save_storyboard(ctx, project.id, content)


def _configure_lip_sync_adapters(ctx, *, enabled=True, lip_sync=True, missing=()):
    ctx.settings = ctx.settings.model_copy(update={
        "enable_magic_hour_lip_sync": enabled, "video_provider": "magic_hour",
        "avatar_provider": "magic_hour", "speech_provider": "elevenlabs"})
    video, avatar, speech = (ctx.providers.get(kind) for kind in ("video", "avatar", "speech"))
    video.info.name, video.info.model = "magic_hour", "ltx-2.5"
    video.info.capabilities = Capabilities(("text_to_video",), resolutions=("480p",),
                                           min_duration=1, max_duration=60)
    video.info.missing = list(missing)
    avatar.info.name = "magic_hour"
    avatar.info.capabilities = Capabilities(("lip_sync",) if lip_sync else (), resolutions=("480p",),
                                            min_duration=0.1, max_duration=300)
    avatar.info.missing = list(missing)
    speech.info.name = "elevenlabs"
    speech.info.capabilities = Capabilities(("tts",))
    speech.info.missing = list(missing)
    speech.extension = "mp3"


def test_lip_sync_disabled_is_rejected_before_storyboard_approval(ctx):
    project, job_id, _ = awaiting(ctx, video_type="cinematic", target_duration=10, resolution="480p")
    _configure_lip_sync_adapters(ctx, enabled=False)
    board = _mark_lip_sync_required(ctx, project, job_id)
    with pytest.raises(AppError, match="ENABLE_MAGIC_HOUR_LIP_SYNC is off") as error:
        svc.approve_storyboard(ctx, project.id, board.version)
    assert error.value.details["reason"] == "feature_disabled"
    assert not svc.project_scenes(ctx, project.id)
    assert svc.latest_storyboard(ctx, project.id).approved_at is None


@pytest.mark.parametrize(("lip_sync", "missing", "reason"), [
    (False, (), "unsupported_lip_sync_provider"),
    (True, ("MAGIC_HOUR_API_KEY",), "missing_credentials"),
])
def test_lip_sync_unsupported_and_missing_credentials_rejected_before_approval(
        ctx, lip_sync, missing, reason):
    project, job_id, _ = awaiting(ctx, video_type="cinematic", target_duration=10, resolution="480p")
    _configure_lip_sync_adapters(ctx, enabled=True, lip_sync=lip_sync, missing=missing)
    board = _mark_lip_sync_required(ctx, project, job_id)
    with pytest.raises(AppError) as error:
        svc.approve_storyboard(ctx, project.id, board.version)
    assert error.value.code == "UNSUPPORTED_CAPABILITY"
    assert error.value.details["reason"] == reason
    assert not svc.project_scenes(ctx, project.id)


def test_lip_sync_configuration_is_safe_and_available_only_when_complete(ctx):
    _configure_lip_sync_adapters(ctx, enabled=True)
    status = svc.lip_sync_configuration(ctx)
    assert status == {"enabled": True, "supported": True, "configured": True, "available": True}
    _configure_lip_sync_adapters(ctx, enabled=False)
    assert not svc.lip_sync_configuration(ctx)["available"]


def test_magic_hour_capabilities_are_constrained_to_free_480p(make_ctx):
    ctx = make_ctx(video_provider="magic_hour", avatar_provider="magic_hour",
                   magic_hour_api_key="not-used", magic_hour_billing="free")
    assert ctx.providers.get("video").info.model == "ltx-2.5"
    assert ctx.providers.get("video").info.capabilities.resolutions == ("480p",)
    assert ctx.providers.get("avatar").info.capabilities.resolutions == ("480p",)
    with pytest.raises(AppError, match="480p"):
        svc.create_project(ctx, ProjectCreate(title="t", prompt="p", resolution="720p"))

    avatar_ctx = make_ctx(avatar_provider="magic_hour", magic_hour_api_key="not-used",
                          magic_hour_billing="free")
    with pytest.raises(AppError, match="presenter scenes"):
        svc.create_project(avatar_ctx, ProjectCreate(
            title="presenter", prompt="p", video_type="presenter", resolution="720p"))


def test_runtime_settings_limit_and_disable(ctx):
    write_settings(ctx, SettingsUpdate(max_video_duration_seconds=8, disabled_providers=["mock_llm"]))
    assert read_settings(ctx)["enable_paid_providers"] is False
    with pytest.raises(AppError):
        svc.create_project(ctx, ProjectCreate(title="t", prompt="p", target_duration=20))
    _, job_id, _ = awaiting(ctx, target_duration=5)
    assert ctx.repo.get(Job, job_id).error_code == "PROVIDER_DISABLED"


def test_edit_reorder_rewrite_and_version_check(ctx):
    project, job_id, _ = awaiting(ctx)
    content = svc.latest_storyboard(ctx, project.id).content_json
    first, second = content["scenes"][0], content["scenes"][1]
    saved = svc.save_storyboard(ctx, project.id, {**content, "scenes": [
        {**second, "scene_number": 1}, {**first, "scene_number": 2}]})
    assert saved.version == 2 and saved.content_json["scenes"][0]["visual_prompt"] == second["visual_prompt"]
    rewritten = svc.rewrite_prompt(ctx, project.id, 1, "warmer")
    assert rewritten.version == 3 and "warmer" in rewritten.content_json["scenes"][0]["visual_prompt"]
    assert [c.status for c in ctx.repo.list(ProviderCall, job_id=job_id)][-1] == "succeeded"
    with pytest.raises(AppError):
        svc.approve_storyboard(ctx, project.id, version=1)
    too_long = {**content, "scenes": [{**first, "duration_seconds": 30}]}
    with pytest.raises(AppError):
        svc.save_storyboard(ctx, project.id, too_long)


def test_call_limit_applies_to_real_providers_only(ctx):
    write_settings(ctx, SettingsUpdate(max_provider_calls_per_job=1))
    project, job_id, pipe = awaiting(ctx)
    svc.approve_storyboard(ctx, project.id)
    assert pipe.drive(job_id).status == S.COMPLETED


def test_delete_project_removes_rows_and_files(ctx):
    project, job_id, pipe = awaiting(ctx)
    with pytest.raises(AppError):
        svc.rewrite_prompt(ctx, project.id, 99, "")
    svc.approve_storyboard(ctx, project.id)
    with pytest.raises(AppError):
        svc.delete_project(ctx, project.id)  # still active
    pipe.drive(job_id)
    paths = [ctx.storage.path(a.storage_key) for a in ctx.repo.list(Asset, project_id=project.id)]
    svc.delete_project(ctx, project.id)
    assert not any(p.exists() for p in paths)
    assert ctx.repo.list(Project) == [] and ctx.repo.list(Scene) == [] and ctx.repo.list(Job) == []
