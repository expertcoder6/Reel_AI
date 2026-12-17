"""Strict schema for LLM-produced and user-edited storyboards."""
from __future__ import annotations

from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SceneType = Literal["cinematic", "presenter"]
VideoType = Literal["cinematic", "presenter", "mixed"]


class StoryboardScene(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    scene_id: str = Field(default_factory=lambda: str(uuid4()))
    scene_number: int = Field(ge=1)
    scene_type: SceneType
    duration_seconds: float = Field(ge=2, le=30)
    visual_prompt: str = Field(min_length=3, max_length=2000)
    camera_movement: str = Field(default="", max_length=300)
    camera_framing: str = Field(default="", max_length=200)
    lighting: str = Field(default="", max_length=300)
    environment: str = Field(default="", max_length=500)
    characters: str = Field(default="", max_length=500)
    character_id: str = Field(default="", max_length=100)
    character_action: str = Field(default="", max_length=500)
    facial_expression: str = Field(default="", max_length=300)
    voiceover_text: str = Field(default="", max_length=1000)
    spoken_dialogue_text: str = Field(default="", max_length=1000)
    audio_instructions: str = Field(default="", max_length=500)
    speaker_visible: bool = False
    lip_sync_required: bool = False
    transition: Literal["cut", "fade"] = "cut"

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_dialogue(cls, value):
        # Older saved storyboards had one text field. Preserve their lip-sync
        # script while keeping new voice-over and dialogue fields independent.
        if (isinstance(value, dict) and "spoken_dialogue_text" not in value
                and value.get("lip_sync_required") and value.get("scene_type") == "cinematic"):
            value = {**value, "spoken_dialogue_text": value.get("voiceover_text", ""), "voiceover_text": ""}
        return value

    @field_validator("scene_id")
    @classmethod
    def _valid_scene_id(cls, value: str) -> str:
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise ValueError("scene_id must be a UUID") from exc

    @model_validator(mode="after")
    def _presenter_needs_speech(self):
        if self.scene_type == "presenter" and not self.voiceover_text:
            raise ValueError("a presenter scene needs voiceover_text")
        if self.lip_sync_required and not self.speaker_visible:
            raise ValueError("lip_sync_required needs a visible speaking character")
        if self.lip_sync_required and self.scene_type != "cinematic":
            raise ValueError("presenter scenes use Talking Photo and do not need an additional Lip Sync operation")
        if self.lip_sync_required and not self.spoken_dialogue_text:
            raise ValueError(f"Scene {self.scene_number}: lip_sync_required needs spoken dialogue.")
        if self.lip_sync_required and self.voiceover_text:
            raise ValueError(
                f"Scene {self.scene_number}: use either spoken dialogue or voice-over "
                "for a lip-sync scene, not both."
            )
        return self


class Storyboard(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    concept: str = Field(default="", max_length=2000)
    target_audience: str = Field(default="", max_length=500)
    video_type: VideoType
    language: str = Field(min_length=2, max_length=40)
    target_duration_seconds: float = Field(gt=0)
    character_sheet: str = Field(default="", max_length=500)
    scenes: list[StoryboardScene] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_order_and_type(self):
        for number, scene in enumerate(self.scenes, start=1):
            if scene.scene_number != number:
                raise ValueError(f"scene ordering is invalid: expected scene_number {number}")
        scene_ids = [scene.scene_id for scene in self.scenes]
        if len(scene_ids) != len(set(scene_ids)):
            raise ValueError("scene_id values must be unique")
        kinds = {scene.scene_type for scene in self.scenes}
        if self.video_type != "mixed" and kinds != {self.video_type}:
            raise ValueError(f"a {self.video_type} video may only contain {self.video_type} scenes")
        return self

    @property
    def script(self) -> str:
        return "\n".join(s.voiceover_text for s in self.scenes if s.voiceover_text)

    def check_limits(self, max_scenes: int, max_total: float, max_scene: float) -> None:
        problems = []
        if len(self.scenes) > max_scenes:
            problems.append(f"at most {max_scenes} scenes are allowed")
        if any(s.duration_seconds > max_scene for s in self.scenes):
            problems.append(f"each scene must be at most {max_scene:g} seconds")
        if sum(s.duration_seconds for s in self.scenes) > max_total + 0.5:
            problems.append(f"total duration must be at most {max_total:g} seconds")
        if problems:
            raise ValueError("; ".join(problems))

    def check_target_duration(self, target_duration: float, tolerance: float = 0.5) -> None:
        total = sum(scene.duration_seconds for scene in self.scenes)
        if abs(total - target_duration) > tolerance:
            raise ValueError(
                f"scene durations total {total:g}s; requested video duration is {target_duration:g}s "
                f"(tolerance {tolerance:g}s)"
            )
