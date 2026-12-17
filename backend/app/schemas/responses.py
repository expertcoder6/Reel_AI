"""API output shapes. Internal paths, task ids and locks are not exposed."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.schemas.records import Asset, JobEvent, Project, StoryboardRecord


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")


class JobOut(Out):
    id: str
    project_id: str
    status: str
    current_step: str
    progress_metadata: dict[str, Any]
    error_code: str | None
    error_message: str | None
    error_retryable: bool
    paid_approved: bool
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class SceneOut(Out):
    id: str
    scene_number: int
    scene_type: str
    duration: float
    visual_prompt: str
    narration_text: str
    camera_framing: str
    character_id: str
    character_action: str
    facial_expression: str
    speaker_visible: bool
    lip_sync_required: bool
    status: str
    provider_name: str | None
    error_code: str | None
    error_message: str | None


class AssetOut(Out):
    id: str
    project_id: str
    scene_id: str | None
    asset_type: str
    file_name: str
    mime_type: str
    file_size: int
    duration: float | None
    width: int | None
    height: int | None
    provider: str
    created_at: datetime


class ProjectOut(Project):
    pass


class ProjectDetail(Out):
    project: ProjectOut
    job: JobOut | None
    final_asset: AssetOut | None


class ProjectPage(Out):
    items: list[ProjectDetail]
    total: int
    limit: int
    offset: int


class ProjectCreated(Out):
    project_id: str
    job_id: str


def job_out(job) -> JobOut:
    out = JobOut.model_validate(job)
    out.progress_metadata = {k: v for k, v in out.progress_metadata.items() if k != "task_token"}
    return out


def asset_out(asset: Asset) -> AssetOut:
    return AssetOut.model_validate(asset)


__all__ = ["AssetOut", "JobEvent", "JobOut", "ProjectCreated", "ProjectDetail", "ProjectPage",
           "SceneOut", "StoryboardRecord", "asset_out", "job_out"]
