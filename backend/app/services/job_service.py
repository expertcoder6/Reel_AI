from __future__ import annotations

from app.container import Context
from app.core.exceptions import AppError
from app.schemas.records import Job, JobEvent, utcnow
from app.schemas.states import JobStatus, can_transition


class JobInterrupted(Exception):
    """The job changed underneath the worker (usually cancelled)."""


def transition(ctx: Context, job_id: str, new: JobStatus, message: str = "",
               error: AppError | None = None, **fields) -> Job:
    job = ctx.repo.get(Job, job_id)
    if not can_transition(JobStatus(job.status), new):
        raise AppError("CONFLICT", f"Cannot move a job from {job.status} to {new}.")
    fields.update(current_step=message, error_code=error.code if error else None,
                  error_message=error.message if error else None,
                  error_retryable=bool(error and error.retryable), updated_at=utcnow())
    if new == JobStatus.COMPLETED:
        fields["completed_at"] = utcnow()
    elif job.started_at is None and new != JobStatus.CANCELLED:
        fields["started_at"] = utcnow()
    event = JobEvent(job_id=job_id, from_status=job.status, to_status=new,
                     message=error.message if error else message,
                     metadata_json={"error_code": error.code, **error.details} if error else {})
    if not ctx.repo.transition_job(job_id, job.status, new, job.project_id, fields, event):
        raise JobInterrupted(job_id)
    return ctx.repo.get(Job, job_id)


def note(ctx: Context, job_id: str, message: str, event_metadata: dict | None = None,
         **progress) -> None:
    """Record real progress inside a stage."""
    job = ctx.repo.get(Job, job_id)
    ctx.repo.update(Job, job_id, current_step=message,
                    progress_metadata={**job.progress_metadata, **progress})
    ctx.repo.add(JobEvent(job_id=job_id, from_status=job.status, to_status=job.status,
                          message=message, metadata_json=event_metadata or {}))
