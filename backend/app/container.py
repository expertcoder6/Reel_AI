"""Wiring shared by the API, the worker and tests."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import Settings
from app.db.repository import Repository
from app.media.composer import Composer
from app.media.ffmpeg import FFmpeg
from app.providers.http import download
from app.providers.registry import ProviderRegistry
from app.schemas.records import AppSetting
from app.services.storage_service import LocalStorage, Storage


@dataclass
class Context:
    settings: Settings
    repo: Repository
    storage: Storage
    ff: FFmpeg
    composer: Composer
    providers: ProviderRegistry
    tmp: Path
    download: Callable = field(default=download)

    def runtime(self) -> dict:
        """Environment limits overlaid with the safe, user-editable overrides."""
        base = {name: getattr(self.settings, name) for name in
                ("max_scenes_per_project", "max_video_duration_seconds",
                 "max_scene_duration_seconds", "max_provider_calls_per_job")}
        base["disabled_providers"] = []
        rows = self.repo.list(AppSetting, key="runtime")
        if rows:
            base.update(rows[-1].value_json)
        return base


def build_context(settings: Settings, repo: Repository, overrides: dict | None = None) -> Context:
    storage = LocalStorage(settings.storage_root)
    tmp = storage.root / "temp"
    tmp.mkdir(parents=True, exist_ok=True)
    ff = FFmpeg(settings.ffmpeg_path, settings.ffprobe_path)
    return Context(settings, repo, storage, ff, Composer(ff),
                   ProviderRegistry(settings, ff, tmp, overrides), tmp)
