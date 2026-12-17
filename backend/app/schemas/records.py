"""Persisted records. The SQL tables in alembic/ mirror these fields one to one."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.states import JobStatus


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Record(BaseModel):
    id: str = Field(default_factory=new_id)
    created_at: datetime = Field(default_factory=utcnow)


class Project(Record):
    title: str
    description: str = ""
    prompt: str = ""
    script: str = ""
    video_type: str = "cinematic"
    status: str = JobStatus.DRAFT
    target_duration: int = 20
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    language: str = "English"
    voice_id: str = ""
    style: str = "cinematic"
    transition: str = "fade"
    subtitles: bool = True
    music_volume: float = 0.15
    narration_volume: float = 1.0
    auto_approve: bool = False
    idempotency_key: str | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class Job(Record):
    project_id: str
    status: str = JobStatus.DRAFT
    current_step: str = ""
    progress_metadata: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    error_retryable: bool = False
    paid_approved: bool = False
    locked_until: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class StoryboardRecord(Record):
    project_id: str
    version: int
    content_json: dict[str, Any]
    approved_at: datetime | None = None


class Scene(Record):
    project_id: str
    storyboard_id: str
    scene_number: int
    scene_type: str
    duration: float
    visual_prompt: str
    narration_text: str = ""
    camera_movement: str = ""
    camera_framing: str = ""
    lighting: str = ""
    environment: str = ""
    characters: str = ""
    character_id: str = ""
    character_action: str = ""
    facial_expression: str = ""
    speaker_visible: bool = False
    lip_sync_required: bool = False
    transition: str = "cut"
    status: str = "PENDING"
    provider_name: str | None = None
    provider_task_id: str | None = None
    # "" | "submitting" | "submitted": used to avoid double submission after a crash.
    submit_state: str = ""
    submitted_at: datetime | None = None
    attempts: int = 0
    error_code: str | None = None
    error_message: str | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class Asset(Record):
    project_id: str
    scene_id: str | None = None
    # reference_image | presenter_image | music | scene_clip | lip_sync_video | narration | subtitles |
    # storyboard | metadata | final_video
    asset_type: str
    storage_key: str
    file_name: str
    mime_type: str
    file_size: int = 0
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    provider: str = "upload"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ProviderCall(Record):
    job_id: str
    scene_id: str | None = None
    provider: str
    operation: str
    model: str = ""
    status: str
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    response_metadata: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    duration_ms: int = 0
    estimated_cost: float | None = None


class ProviderUsage(Record):
    provider: str
    observation: str  # quota_exhausted | unavailable | credits_charged
    value: float | None = None
    unavailable_until: datetime | None = None


class JobEvent(Record):
    job_id: str
    from_status: str | None = None
    to_status: str
    message: str = ""
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class AppSetting(Record):
    key: str
    value_json: dict[str, Any]
