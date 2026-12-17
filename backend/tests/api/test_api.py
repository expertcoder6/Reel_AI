"""HTTP layer tests. Skipped automatically when FastAPI is not installed."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient  # noqa: E402

from app.agents.pipeline import Pipeline  # noqa: E402
from app.api import deps  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.project import ProjectCreate  # noqa: E402
from app.schemas.records import Job, Scene, StoryboardRecord  # noqa: E402
from app.schemas.states import JobStatus as S  # noqa: E402
from app.services import project_service as svc  # noqa: E402


@pytest.fixture
def client(ctx, monkeypatch):
    app.dependency_overrides[deps.get_context] = lambda: ctx
    monkeypatch.setattr("app.api.v1.endpoints.projects.enqueue", lambda job_id: None)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_create_list_and_errors(client):
    body = {"title": "t", "prompt": "p", "resolution": "480p", "target_duration": 5}
    created = client.post("/api/v1/projects", json=body)
    assert created.status_code == 201
    assert client.get("/api/v1/projects").json()["total"] == 1
    assert client.get("/api/v1/projects/nope").json()["error"]["code"] == "NOT_FOUND"
    assert client.post("/api/v1/projects", json={"title": "t"}).json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/health").json() == {"status": "ok"}


def test_trial_approval_route_dispatches_job(client, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.jobs.svc.approve_agnes_trial",
                        lambda context, current_job_id: context.repo.get(Job, current_job_id))
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", dispatched.append)

    response = client.post(f"/api/v1/jobs/{job_id}/approve-trial")
    assert response.status_code == 202
    assert response.json()["id"] == job_id
    assert dispatched == [job_id]


def test_generation_approval_route_resumes_only_explicitly_approved_work(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    operation = {
        "operation_id": "magic_hour:video:scene-1:1", "provider": "magic_hour",
        "model": "ltx-2.5", "billing": "free", "operation": "video", "scene_id": "scene-1",
        "scene_number": 1, "attempt": 1, "duration_seconds": 5, "resolution": "480p",
        "input_characters": None, "request_fingerprint": "fingerprint", "estimated_credits": 120,
    }
    ctx.repo.update(Job, job_id, status="AWAITING_USER_APPROVAL",
                    error_code="GENERATION_APPROVAL_REQUIRED",
                    progress_metadata={"pending_generation_approval": {
                        "key": "job-approval", "scope": "job", "operations": [operation],
                        "new_operations": [operation], "provider_models": [
                            {"provider": "magic_hour", "model": "ltx-2.5"}],
                        "scene_count": 1, "total_duration_seconds": 5, "resolution": "480p",
                        "estimated_credits": 120, "estimated_credits_complete": True,
                        "unestimated_operations": []}})
    transition_calls = []
    transition_job = ctx.repo.transition_job

    def record_transition(*args, **kwargs):
        transition_calls.append(args[4])
        return transition_job(*args, **kwargs)

    monkeypatch.setattr(ctx.repo, "transition_job", record_transition)
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", dispatched.append)

    response = client.post(f"/api/v1/jobs/{job_id}/approve-generation",
                           json={"key": "job-approval"})

    assert response.status_code == 202
    assert response.json()["status"] == "REFERENCE_GENERATING"
    assert response.json()["progress_metadata"]["pending_generation_approval"] is None
    assert transition_calls[0]["progress_metadata"]["generation_approval_history"][-1]["key"] == \
        "job-approval"
    approval = response.json()["progress_metadata"]["generation_approval"]
    assert approval["approved_budget_credits"] == 120
    assert approval["operations"] == [operation]
    assert dispatched == [job_id]


def test_duplicate_approval_does_not_approve_a_later_operation(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    first_key = "approval-first"
    ctx.repo.update(Job, job_id, status="AWAITING_USER_APPROVAL",
                    error_code="GENERATION_APPROVAL_REQUIRED",
                    progress_metadata={"pending_generation_approval": {
                        "key": first_key, "provider": "magic_hour", "model": "ltx-2.5"}})
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", lambda job_id: None)
    first = client.post(f"/api/v1/jobs/{job_id}/approve-generation", json={"key": first_key})
    assert first.status_code == 202

    second_key = "approval-second"
    approved_job = ctx.repo.get(Job, job_id)
    ctx.repo.update(Job, job_id, status="AWAITING_USER_APPROVAL",
                    error_code="GENERATION_APPROVAL_REQUIRED",
                    progress_metadata={**approved_job.progress_metadata,
                                       "pending_generation_approval": {"key": second_key}})
    duplicate = client.post(f"/api/v1/jobs/{job_id}/approve-generation", json={"key": first_key})

    assert duplicate.status_code == 202
    assert duplicate.json()["progress_metadata"]["pending_generation_approval"]["key"] == second_key


def test_generation_approval_rejects_wrong_key(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    ctx.repo.update(Job, job_id, status="AWAITING_USER_APPROVAL",
                    error_code="GENERATION_APPROVAL_REQUIRED",
                    progress_metadata={"pending_generation_approval": {"key": "expected"}})
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", dispatched.append)

    response = client.post(f"/api/v1/jobs/{job_id}/approve-generation", json={"key": "stale"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert ctx.repo.get(Job, job_id).progress_metadata["pending_generation_approval"]["key"] == "expected"
    assert dispatched == []


def test_retry_dispatch_route_only_dispatches_flagged_active_jobs(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    ctx.repo.update(Job, job_id, status=S.REFERENCE_GENERATING,
                    progress_metadata={"queue_dispatch_pending": True})
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", dispatched.append)

    response = client.post(f"/api/v1/jobs/{job_id}/resume")

    assert response.status_code == 202
    assert dispatched == [job_id]


def test_regenerate_during_generation_approval_returns_actionable_conflict(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p", "resolution": "480p"})
    project_id, job_id = created.json()["project_id"], created.json()["job_id"]
    assert Pipeline(ctx).drive(job_id).status == S.AWAITING_STORYBOARD_APPROVAL
    svc.approve_storyboard(ctx, project_id)
    scene = svc.project_scenes(ctx, project_id)[0]
    ctx.repo.update(Scene, scene.id, status="SUBMITTED", provider_task_id="task-already-submitted",
                    submit_state="submitted")
    ctx.repo.update(
        Job, job_id, status=S.AWAITING_USER_APPROVAL, error_code="GENERATION_APPROVAL_REQUIRED",
        progress_metadata={"pending_generation_approval": {
            "key": f"magic_hour:video:{scene.id}", "provider": "magic_hour", "scene_number": 2}})
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.scenes.enqueue", dispatched.append)

    response = client.post(f"/api/v1/scenes/{scene.id}/regenerate")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert "scene 2 is pending" in response.json()["error"]["message"]
    assert "Approve it or cancel the job" in response.json()["error"]["message"]
    assert ctx.repo.get(Scene, scene.id).provider_task_id == "task-already-submitted"
    assert dispatched == []


def test_uncertain_job_retry_route_does_not_dispatch(client, ctx, monkeypatch):
    created = client.post("/api/v1/projects", json={"title": "t", "prompt": "p"})
    job_id = created.json()["job_id"]
    ctx.repo.update(
        Job, job_id, status="FAILED", error_code="SUBMISSION_UNCERTAIN",
        error_message="A provider task may already exist.", error_retryable=False)
    dispatched = []
    monkeypatch.setattr("app.api.v1.endpoints.jobs.enqueue", dispatched.append)

    response = client.post(f"/api/v1/jobs/{job_id}/retry")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SUBMISSION_UNCERTAIN"
    assert response.json()["error"]["retryable"] is False
    assert "provider dashboard" in response.json()["error"]["message"]
    assert dispatched == []


def test_storyboard_save_reload_and_approval_preserve_dialogue(client, ctx, monkeypatch):
    project, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p",
                                                          target_duration=5, resolution="480p"))
    project_id, job_id = project.id, job.id
    assert Pipeline(ctx).drive(job_id).status == S.AWAITING_STORYBOARD_APPROVAL
    monkeypatch.setattr(svc, "validate_lip_sync_capability", lambda *_: None)
    initial = client.get(f"/api/v1/projects/{project_id}/storyboard").json()
    content = initial["content_json"]
    content["scenes"][0].update(speaker_visible=True, lip_sync_required=True,
                                voiceover_text="",
                                spoken_dialogue_text="Hello, camera.")
    saved = client.patch(f"/api/v1/projects/{project_id}/storyboard", json={"content": content})
    assert saved.status_code == 200
    reloaded = client.get(f"/api/v1/projects/{project_id}/storyboard").json()
    assert reloaded["content_json"]["scenes"][0]["spoken_dialogue_text"] == "Hello, camera."
    assert reloaded["content_json"]["scenes"][0]["voiceover_text"] == ""

    monkeypatch.setattr("app.api.v1.endpoints.storyboards.enqueue", lambda _: None)
    approved = client.post(f"/api/v1/projects/{project_id}/storyboard/approve",
                           json={"version": reloaded["version"]})
    assert approved.status_code == 202
    assert ctx.repo.get(Job, job_id).status == S.REFERENCE_GENERATING
    scene = svc.project_scenes(ctx, project_id)[0]
    assert scene.narration_text == "Hello, camera."
    record = svc.latest_storyboard(ctx, project_id)
    assert record.approved_at is not None


def test_storyboard_error_names_scene_with_missing_dialogue(client, ctx):
    project, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p",
                                                          target_duration=5, resolution="480p"))
    project_id, job_id = project.id, job.id
    assert Pipeline(ctx).drive(job_id).status == S.AWAITING_STORYBOARD_APPROVAL
    content = svc.latest_storyboard(ctx, project_id).content_json
    content["scenes"][0].update(speaker_visible=True, lip_sync_required=True,
                                voiceover_text="Voice-over only", spoken_dialogue_text="   ")
    response = client.patch(f"/api/v1/projects/{project_id}/storyboard", json={"content": content})
    assert response.status_code == 422
    assert "Scene 1" in response.json()["error"]["message"]


def test_lip_sync_rejects_competing_voiceover_and_dialogue(client, ctx):
    project, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p",
                                                          target_duration=5, resolution="480p"))
    project_id, job_id = project.id, job.id
    assert Pipeline(ctx).drive(job_id).status == S.AWAITING_STORYBOARD_APPROVAL
    content = svc.latest_storyboard(ctx, project_id).content_json
    content["scenes"][0].update(speaker_visible=True, lip_sync_required=True,
                                voiceover_text="Another voice", spoken_dialogue_text="Hello")
    response = client.patch(f"/api/v1/projects/{project_id}/storyboard", json={"content": content})
    assert response.status_code == 422
    assert "either spoken dialogue or voice-over" in response.json()["error"]["message"]


def test_approval_rejects_invalid_persisted_dialogue_with_scene_error(client, ctx):
    project, job = svc.create_project(ctx, ProjectCreate(title="t", prompt="p",
                                                          target_duration=5, resolution="480p"))
    assert Pipeline(ctx).drive(job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    record = svc.latest_storyboard(ctx, project.id)
    content = record.content_json
    content["scenes"][0].update(speaker_visible=True, lip_sync_required=True,
                                spoken_dialogue_text="   ", voiceover_text="Voice-over only")
    ctx.repo.update(StoryboardRecord, record.id, content_json=content)

    response = client.post(f"/api/v1/projects/{project.id}/storyboard/approve",
                           json={"version": record.version})

    assert response.status_code == 422
    assert "Scene 1" in response.json()["error"]["message"]
    assert ctx.repo.get(Job, job.id).status == S.AWAITING_STORYBOARD_APPROVAL
    assert svc.project_scenes(ctx, project.id) == []
