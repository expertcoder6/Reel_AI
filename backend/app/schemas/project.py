from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.storyboard import VideoType

AspectRatio = Literal["16:9", "9:16", "1:1"]
Resolution = Literal["480p", "720p", "1080p"]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(default="", max_length=4000)
    script: str = Field(default="", max_length=10000)
    video_type: VideoType = "cinematic"
    target_duration: int = Field(default=20, ge=4, le=600)
    aspect_ratio: AspectRatio = "16:9"
    resolution: Resolution = "720p"
    language: str = Field(default="English", min_length=2, max_length=40)
    voice_id: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9_-]*$")
    style: str = Field(default="cinematic", max_length=200)
    transition: Literal["cut", "fade"] = "fade"
    subtitles: bool = True
    music_volume: float = Field(default=0.15, ge=0, le=1)
    narration_volume: float = Field(default=1.0, ge=0, le=2)
    auto_approve: bool = False
    # Queue immediately. Set false to upload files first, then call generate-script.
    start: bool = True

    @model_validator(mode="after")
    def _need_input(self):
        if not self.prompt and not self.script:
            raise ValueError("provide a prompt or a script")
        return self


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    music_volume: float | None = Field(default=None, ge=0, le=1)
    narration_volume: float | None = Field(default=None, ge=0, le=2)
    subtitles: bool | None = None
    transition: Literal["cut", "fade"] | None = None


class SceneUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    visual_prompt: str | None = Field(default=None, min_length=3, max_length=2000)
    voiceover_text: str | None = Field(default=None, max_length=1000)
    camera_framing: str | None = Field(default=None, max_length=200)
    character_id: str | None = Field(default=None, max_length=100)
    character_action: str | None = Field(default=None, max_length=500)
    facial_expression: str | None = Field(default=None, max_length=300)
    scene_type: Literal["cinematic", "presenter"] | None = None
    speaker_visible: bool | None = None
    lip_sync_required: bool | None = None
    duration_seconds: float | None = Field(default=None, ge=2, le=30)


class GenerationApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=128)


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_scenes_per_project: int | None = Field(default=None, ge=1, le=100)
    max_video_duration_seconds: int | None = Field(default=None, ge=4, le=600)
    max_scene_duration_seconds: int | None = Field(default=None, ge=2, le=30)
    max_provider_calls_per_job: int | None = Field(default=None, ge=1, le=1000)
    disabled_providers: list[str] | None = None
