"""Provider contracts. Generation providers are submit/poll so tasks survive restarts."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.schemas.storyboard import Storyboard, StoryboardScene


@dataclass(frozen=True)
class Capabilities:
    operations: tuple[str, ...]
    aspect_ratios: tuple[str, ...] = ("16:9", "9:16", "1:1")
    resolutions: tuple[str, ...] = ("480p", "720p", "1080p")
    min_duration: float = 2
    max_duration: float = 30
    reference_images: bool = False
    notes: str = ""


@dataclass
class ProviderInfo:
    name: str
    kind: str  # llm | image | video | avatar | speech
    model: str
    billing: str  # free | trial | paid | "" (unconfirmed, treated as paid)
    capabilities: Capabilities
    missing: list[str] = field(default_factory=list)
    cost_per_second: float | None = None
    verification: str = "not tested against the real API"

    @property
    def is_mock(self) -> bool:
        return self.name.startswith("mock")


@dataclass
class TaskStatus:
    state: Literal["pending", "succeeded", "failed"]
    result_url: str | None = None
    result_path: Path | None = None  # used by mock providers
    error: str | None = None
    credits_charged: float | None = None


@dataclass
class VideoRequest:
    prompt: str
    duration: float
    aspect_ratio: str
    resolution: str
    reference_images: list[Path] = field(default_factory=list)
    idempotency_key: str = ""
    generate_audio: bool = True


@dataclass
class AvatarRequest:
    image: Path
    audio: Path
    audio_duration: float
    aspect_ratio: str
    resolution: str
    idempotency_key: str


class Provider(ABC):
    info: ProviderInfo

    def check_connection(self) -> str:
        """Cheap, non-generating check. Raise AppError on failure."""
        return "No free connection check is available; configuration only was checked."


class LLMProvider(Provider):
    @abstractmethod
    def generate_storyboard(self, brief: dict) -> Storyboard: ...

    @abstractmethod
    def rewrite_scene(self, scene: StoryboardScene, instruction: str) -> str: ...


class ImageProvider(Provider):
    @abstractmethod
    def generate_image(self, prompt: str, aspect_ratio: str, out: Path) -> None: ...


class VideoProvider(Provider):
    def estimate_credits(self, request: VideoRequest) -> int | None:
        return None

    @abstractmethod
    def submit(self, request: VideoRequest) -> str: ...

    @abstractmethod
    def poll(self, task_id: str) -> TaskStatus: ...


class AvatarProvider(Provider):
    @abstractmethod
    def submit(self, request: AvatarRequest) -> str: ...

    @abstractmethod
    def poll(self, task_id: str) -> TaskStatus: ...


class SpeechProvider(Provider):
    extension = "mp3"

    @abstractmethod
    def synthesize(self, text: str, language: str, voice_id: str, out: Path) -> None: ...
