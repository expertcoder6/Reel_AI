from fastapi import APIRouter, Depends, Query

from app.api.deps import enqueue, get_context, rate_limit
from app.container import Context
from app.core.exceptions import AppError
from app.schemas.project import GenerationApprovalRequest
from app.schemas.records import Job, JobEvent
from app.schemas.responses import JobOut, job_out
from app.schemas.states import ACTIVE, JobStatus
from app.services import project_service as svc

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobOut)
def show(job_id: str, ctx: Context = Depends(get_context)):
    return job_out(ctx.repo.get(Job, job_id))


@router.get("/{job_id}/events", response_model=list[JobEvent])
def events(job_id: str, ctx: Context = Depends(get_context), limit: int = Query(100, ge=1, le=500)):
    ctx.repo.get(Job, job_id)
    return ctx.repo.list(JobEvent, job_id=job_id)[-limit:]


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: str, ctx: Context = Depends(get_context)):
    return job_out(svc.cancel_job(ctx, job_id))


@router.post("/{job_id}/retry", status_code=202, response_model=JobOut, dependencies=[Depends(rate_limit)])
def retry(job_id: str, ctx: Context = Depends(get_context)):
    job = svc.retry_job(ctx, job_id)
    enqueue(job.id)
    return job_out(job)


@router.post("/{job_id}/approve-paid", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def approve_paid(job_id: str, ctx: Context = Depends(get_context)):
    job = svc.approve_paid(ctx, job_id)
    enqueue(job.id)
    return job_out(job)


@router.post("/{job_id}/approve-generation", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def approve_generation(job_id: str, request: GenerationApprovalRequest,
                       ctx: Context = Depends(get_context)):
    job = svc.approve_generation(ctx, job_id, request.key)
    enqueue(job.id)
    return job_out(ctx.repo.get(Job, job.id))


@router.post("/{job_id}/resume", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def resume_dispatch(job_id: str, ctx: Context = Depends(get_context)):
    job = ctx.repo.get(Job, job_id)
    if (JobStatus(job.status) not in ACTIVE
            or job.progress_metadata.get("queue_dispatch_pending") is not True):
        raise AppError("CONFLICT", "This job has no pending queue dispatch to retry.")
    enqueue(job.id)
    return job_out(ctx.repo.get(Job, job.id))


@router.post("/{job_id}/approve-trial", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def approve_trial(job_id: str, ctx: Context = Depends(get_context)):
    job = svc.approve_agnes_trial(ctx, job_id)
    enqueue(job.id)
    return job_out(job)


@router.post("/{job_id}/approve-lip-sync", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def approve_lip_sync(job_id: str, ctx: Context = Depends(get_context)):
    job = svc.approve_lip_sync_review(ctx, job_id)
    enqueue(job.id)
    return job_out(ctx.repo.get(Job, job.id))
