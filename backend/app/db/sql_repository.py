"""PostgreSQL implementation of the Repository port. One short transaction per call."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import create_engine, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import AppError
from app.db.models import MODELS, AppSettingRow, JobEventRow, JobRow, ProjectRow
from app.db.repository import AGNES_TRIAL_APPROVAL_KEY
from app.schemas.records import new_id, utcnow


class SqlRepository:
    def __init__(self, url: str):
        self.engine = create_engine(url, pool_pre_ping=True)
        self.session = sessionmaker(self.engine, expire_on_commit=False)

    @staticmethod
    def _record(kind, row):
        return kind(**{name: getattr(row, name) for name in kind.model_fields})

    def add(self, record):
        with self.session.begin() as db:
            db.add(MODELS[type(record)](**record.model_dump()))
        return record

    def get(self, kind, record_id):
        with self.session() as db:
            row = db.get(MODELS[kind], record_id)
            if row is None:
                raise AppError("NOT_FOUND", f"{kind.__name__} not found.")
            return self._record(kind, row)

    def list(self, kind, **filters):
        model = MODELS[kind]
        query = select(model).filter_by(**filters).order_by(model.created_at, model.id)
        with self.session() as db:
            return [self._record(kind, row) for row in db.scalars(query)]

    def update(self, kind, record_id, **fields):
        if "updated_at" in kind.model_fields:
            fields.setdefault("updated_at", utcnow())
        model = MODELS[kind]
        with self.session.begin() as db:
            db.execute(update(model).where(model.id == record_id).values(**fields))
        return self.get(kind, record_id)

    def delete(self, kind, **filters):
        with self.session.begin() as db:
            model = MODELS[kind]
            db.execute(delete(model).where(*[getattr(model, k) == v for k, v in filters.items()]))

    def transition_job(self, job_id, expected, new, project_id, fields, event):
        statement = (update(JobRow).where(JobRow.id == job_id, JobRow.status == expected)
                     .values(status=new, **fields))
        with self.session.begin() as db:
            if db.execute(statement).rowcount != 1:
                return False
            db.add(JobEventRow(**event.model_dump()))
            if db.execute(update(ProjectRow).where(ProjectRow.id == project_id)
                          .values(status=new)).rowcount != 1:
                raise AppError("NOT_FOUND", "Project not found.")
        return True

    def acquire_lock(self, job_id, seconds):
        now = utcnow()
        statement = (update(JobRow)
                     .where(JobRow.id == job_id,
                            or_(JobRow.locked_until.is_(None), JobRow.locked_until < now))
                     .values(locked_until=now + timedelta(seconds=seconds)))
        with self.session.begin() as db:
            return db.execute(statement).rowcount == 1

    def release_lock(self, job_id):
        with self.session.begin() as db:
            db.execute(update(JobRow).where(JobRow.id == job_id).values(locked_until=None))

    def get_agnes_trial_approval(self):
        with self.session() as db:
            row = db.scalar(select(AppSettingRow).where(
                AppSettingRow.key == AGNES_TRIAL_APPROVAL_KEY))
            return dict(row.value_json) if row else None

    def reserve_agnes_trial_approval(self, job_id):
        statement = (insert(AppSettingRow).values(
            id=new_id(), created_at=utcnow(), key=AGNES_TRIAL_APPROVAL_KEY,
            value_json={"job_id": job_id, "state": "approved"})
            .on_conflict_do_nothing(index_elements=[AppSettingRow.key])
            .returning(AppSettingRow.id))
        with self.session.begin() as db:
            return db.scalar(statement) is not None

    def consume_agnes_trial_approval(self, job_id):
        statement = (update(AppSettingRow)
                     .where(AppSettingRow.key == AGNES_TRIAL_APPROVAL_KEY,
                            AppSettingRow.value_json["job_id"].astext == job_id,
                            AppSettingRow.value_json["state"].astext == "approved")
                     .values(value_json={"job_id": job_id, "state": "consumed"}))
        with self.session.begin() as db:
            return db.execute(statement).rowcount == 1
