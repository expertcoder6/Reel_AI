from __future__ import annotations

from celery import Celery

from app.core.config import get_settings

celery = Celery("reelai", broker=get_settings().redis_url, include=["app.tasks.generation_tasks"])
celery.conf.update(task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
                   task_ignore_result=True, broker_connection_retry_on_startup=True,
                   broker_transport_options={"visibility_timeout": 7200})
