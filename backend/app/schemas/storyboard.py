"""Strict schema for LLM-produced and user-edited storyboards."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SceneType = Literal["cinematic", "presenter"]
VideoType = Literal["cinematic", "presenter", "mixed"]


class StoryboardScene(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    scene_number: int = Field(ge=1)
    scene_type: SceneType
    duration_seconds: float = Field(ge=2, le=30)
    visual_prompt: str = Field(min_length=3, max_length=2000)
    camera_movement: str = Field(default="", max_length=300)
    lighting: str = Field(default="", max_length=300)
    environment: str = Field(default="", max_length=500)
    characters: str = Field(default="", max_length=500)
    voiceover_text: str = Field(default="", max_length=1000)
    audio_instructions: str = Field(default="", max_length=500)
    transition: Literal["cut", "fade"] = "cut"

    @model_validator(mode="after")
    def _presenter_needs_speech(self):
        if self.scene_type == "presenter" and not self.voiceover_text:
            raise ValueError("a presenter scene needs voiceover_text")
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
    def _normalise(self):
        for number, scene in enumerate(self.scenes, start=1):
            scene.scene_number = number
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
