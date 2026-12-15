import pytest
from kombu.exceptions import OperationalError

from app.api import deps
from app.core.exceptions import AppError
from app.schemas.project import ProjectCreate
from app.schemas.records import Job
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
