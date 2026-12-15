"""Registry, capabilities, quota view, settings, storyboard editing, deletion."""
import pytest

from app.agents.pipeline import Pipeline
from app.core.exceptions import AppError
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
    saved = svc.save_storyboard(ctx, project.id, {**content, "scenes": [second, first]})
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
