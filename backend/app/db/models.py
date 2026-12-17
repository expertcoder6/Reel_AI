"""SQLAlchemy 2.x models mirroring app/schemas/records.py and schema_0001.sql."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.schemas import records


class Base(DeclarativeBase):
    pass


class ProjectRow(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    script: Mapped[str] = mapped_column(Text)
    video_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    target_duration: Mapped[int] = mapped_column()
    aspect_ratio: Mapped[str] = mapped_column(Text)
    resolution: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    voice_id: Mapped[str] = mapped_column(Text)
    style: Mapped[str] = mapped_column(Text)
    transition: Mapped[str] = mapped_column(Text)
    subtitles: Mapped[bool] = mapped_column()
    music_volume: Mapped[float] = mapped_column()
    narration_volume: Mapped[float] = mapped_column()
    auto_approve: Mapped[bool] = mapped_column()
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JobRow(Base):
    __tablename__ = "generation_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text)
    current_step: Mapped[str] = mapped_column(Text)
    progress_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_retryable: Mapped[bool] = mapped_column()
    paid_approved: Mapped[bool] = mapped_column()
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StoryboardRow(Base):
    __tablename__ = "storyboards"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column()
    content_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SceneRow(Base):
    __tablename__ = "scenes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"))
    storyboard_id: Mapped[str] = mapped_column(String(36), ForeignKey("storyboards.id", ondelete="CASCADE"))
    scene_number: Mapped[int] = mapped_column()
    scene_type: Mapped[str] = mapped_column(Text)
    duration: Mapped[float] = mapped_column()
    visual_prompt: Mapped[str] = mapped_column(Text)
    narration_text: Mapped[str] = mapped_column(Text)
    camera_movement: Mapped[str] = mapped_column(Text)
    camera_framing: Mapped[str] = mapped_column(Text, default="")
    lighting: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(Text)
    characters: Mapped[str] = mapped_column(Text)
    character_id: Mapped[str] = mapped_column(Text, default="")
    character_action: Mapped[str] = mapped_column(Text, default="")
    facial_expression: Mapped[str] = mapped_column(Text, default="")
    speaker_visible: Mapped[bool] = mapped_column(default=False)
    lip_sync_required: Mapped[bool] = mapped_column(default=False)
    transition: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    provider_name: Mapped[str | None] = mapped_column(Text)
    provider_task_id: Mapped[str | None] = mapped_column(Text)
    submit_state: Mapped[str] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AssetRow(Base):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"))
    scene_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("scenes.id", ondelete="SET NULL"))
    asset_type: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(BigInteger)
    duration: Mapped[float | None] = mapped_column()
    width: Mapped[int | None] = mapped_column()
    height: Mapped[int | None] = mapped_column()
    provider: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB)


class ProviderCallRow(Base):
    __tablename__ = "provider_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("generation_jobs.id", ondelete="CASCADE"))
    scene_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("scenes.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    request_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column()
    estimated_cost: Mapped[float | None] = mapped_column()


class ProviderUsageRow(Base):
    __tablename__ = "provider_usage"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(Text)
    observation: Mapped[str] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column()
    unavailable_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobEventRow(Base):
    __tablename__ = "job_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("generation_jobs.id", ondelete="CASCADE"))
    from_status: Mapped[str | None] = mapped_column(Text)
    to_status: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB)


class AppSettingRow(Base):
    __tablename__ = "app_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    key: Mapped[str] = mapped_column(Text, unique=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSONB)


MODELS: dict[type[records.Record], type[Base]] = {
    records.Project: ProjectRow,
    records.Job: JobRow,
    records.StoryboardRecord: StoryboardRow,
    records.Scene: SceneRow,
    records.Asset: AssetRow,
    records.ProviderCall: ProviderCallRow,
    records.ProviderUsage: ProviderUsageRow,
    records.JobEvent: JobEventRow,
    records.AppSetting: AppSettingRow,
}
