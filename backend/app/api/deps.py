from __future__ import annotations

import logging
from functools import lru_cache

from fastapi import Request
from kombu.exceptions import OperationalError

from app.container import Context, build_context
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.security import SlidingWindowLimiter
from app.db.sql_repository import SqlRepository

log = logging.getLogger(__name__)


@lru_cache
def get_context() -> Context:
    settings = get_settings()
    return build_context(settings, SqlRepository(settings.database_url))


@lru_cache
def _limiter() -> SlidingWindowLimiter:
    return SlidingWindowLimiter(get_settings().rate_limit_per_minute)


def rate_limit(request: Request) -> None:
    _limiter().check(request.client.host if request.client else "unknown")


def enqueue(job_id: str) -> None:
    from app.tasks.generation_tasks import dispatch

    try:
        dispatch(job_id)
    except OperationalError as exc:
        log.error("Celery did not accept the queue message for job %s", job_id)
        raise AppError("QUEUE_UNAVAILABLE") from exc
