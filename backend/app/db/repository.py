"""Persistence port plus the in-memory implementation used by tests."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Protocol, TypeVar

from app.core.exceptions import AppError
from app.schemas.records import AppSetting, Job, JobEvent, Project, Record, utcnow

R = TypeVar("R", bound=Record)
AGNES_TRIAL_APPROVAL_KEY = "agnes_trial_generation_approval"


class Repository(Protocol):
    def add(self, record: R) -> R: ...
    def get(self, kind: type[R], record_id: str) -> R: ...
    def list(self, kind: type[R], **filters) -> list[R]: ...
    def update(self, kind: type[R], record_id: str, **fields) -> R: ...
    def delete(self, kind: type[R], **filters) -> None: ...
    def transition_job(self, job_id: str, expected: str, new: str, project_id: str,
                       fields: dict, event: JobEvent) -> bool: ...
    def acquire_lock(self, job_id: str, seconds: int) -> bool: ...
    def release_lock(self, job_id: str) -> None: ...
    def get_agnes_trial_approval(self) -> dict[str, str] | None: ...
    def reserve_agnes_trial_approval(self, job_id: str) -> bool: ...
    def consume_agnes_trial_approval(self, job_id: str) -> bool: ...


class InMemoryRepository:
    def __init__(self):
        self._rows: dict[type, dict[str, Record]] = {}
        self._lock = threading.RLock()

    def _table(self, kind):
        return self._rows.setdefault(kind, {})

    def add(self, record):
        with self._lock:
            self._table(type(record))[record.id] = record.model_copy(deep=True)
        return record

    def get(self, kind, record_id):
        row = self._table(kind).get(record_id)
        if row is None:
            raise AppError("NOT_FOUND", f"{kind.__name__} not found.")
        return row.model_copy(deep=True)

    def list(self, kind, **filters):
        rows = [r.model_copy(deep=True) for r in self._table(kind).values()
                if all(getattr(r, k) == v for k, v in filters.items())]
        return sorted(rows, key=lambda r: r.created_at)

    def update(self, kind, record_id, **fields):
        with self._lock:
            row = self.get(kind, record_id)
            if "updated_at" in kind.model_fields:
                fields.setdefault("updated_at", utcnow())
            row = row.model_copy(update=fields)
            self._table(kind)[record_id] = row
            return row.model_copy(deep=True)

    def delete(self, kind, **filters):
        with self._lock:
            for row in self.list(kind, **filters):
                del self._table(kind)[row.id]

    def transition_job(self, job_id, expected, new, project_id, fields, event):
        with self._lock:
            if self.get(Job, job_id).status != expected:
                return False
            self.get(Project, project_id)
            self.update(Job, job_id, status=new, **fields)
            self.add(event)
            self.update(Project, project_id, status=new)
            return True

    def acquire_lock(self, job_id, seconds):
        with self._lock:
            job = self.get(Job, job_id)
            now: datetime = utcnow()
            if job.locked_until and job.locked_until > now:
                return False
            self.update(Job, job_id, locked_until=now + timedelta(seconds=seconds))
            return True

    def release_lock(self, job_id):
        self.update(Job, job_id, locked_until=None)

    def get_agnes_trial_approval(self):
        with self._lock:
            rows = self.list(AppSetting, key=AGNES_TRIAL_APPROVAL_KEY)
            return dict(rows[-1].value_json) if rows else None

    def reserve_agnes_trial_approval(self, job_id):
        with self._lock:
            if self.list(AppSetting, key=AGNES_TRIAL_APPROVAL_KEY):
                return False
            self.add(AppSetting(key=AGNES_TRIAL_APPROVAL_KEY,
                                value_json={"job_id": job_id, "state": "approved"}))
            return True

    def consume_agnes_trial_approval(self, job_id):
        with self._lock:
            rows = self.list(AppSetting, key=AGNES_TRIAL_APPROVAL_KEY)
            if (not rows or rows[-1].value_json.get("job_id") != job_id
                    or rows[-1].value_json.get("state") != "approved"):
                return False
            self.update(AppSetting, rows[-1].id,
                        value_json={"job_id": job_id, "state": "consumed"})
            return True
