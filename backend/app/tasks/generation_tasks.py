"""One resumable task. All state lives in PostgreSQL; the queue only says "look at this job".

Recovery on worker start assumes ONE worker container (it clears leases of active jobs).
"""
from __future__ import annotations

import logging
import uuid

from celery.signals import worker_process_init, worker_ready

from app.agents.graph import run_graph
from app.agents.pipeline import QUEUES, Pipeline
from app.api.deps import get_context
from app.schemas.records import Job
from app.schemas.states import ACTIVE, JobStatus
from app.tasks.celery_app import celery

log = logging.getLogger(__name__)


def dispatch(job_id: str, countdown: float = 0) -> None:
    """Queue the job. A new token makes any older queued message for it a no-op."""
    ctx = get_context()
    job = ctx.repo.get(Job, job_id)
    if JobStatus(job.status) not in ACTIVE:
        return
    token = uuid.uuid4().hex
    ctx.repo.update(Job, job_id, progress_metadata={
        **job.progress_metadata, "task_token": token, "queue_dispatch_pending": True})
    advance_job.apply_async(args=[job_id, token], countdown=countdown, queue=QUEUES[JobStatus(job.status)])
    current = ctx.repo.get(Job, job_id)
    if current.progress_metadata.get("task_token") == token:
        ctx.repo.update(Job, job_id, progress_metadata={
            **current.progress_metadata, "queue_dispatch_pending": False})


@celery.task(name="reelai.advance_job")
def advance_job(job_id: str, token: str) -> None:
    ctx = get_context()
    job = ctx.repo.get(Job, job_id)
    if job.progress_metadata.get("task_token") != token:
        return
    pipeline = Pipeline(ctx)
    with pipeline.lock(job_id) as got:
        if not got:
            advance_job.apply_async(args=[job_id, token], countdown=15, queue=QUEUES.get(job.status, "script"))
            return
        delay = run_graph(pipeline, job_id)
    dispatch(job_id, countdown=delay or 0)


@worker_process_init.connect
def fresh_connections(**_) -> None:
    get_context.cache_clear()  # forked processes must not share database or HTTP connections


@worker_ready.connect
def recover_interrupted_jobs(**_) -> None:
    ctx = get_context()
    for status in ACTIVE:
        for job in ctx.repo.list(Job, status=status.value):
            log.info("Recovering job %s in %s", job.id, job.status)
            ctx.repo.release_lock(job.id)
            dispatch(job.id)
    ctx.repo.engine.dispose()
