from pathlib import Path

import pytest

from app.container import build_context
from app.core.config import Settings
from app.db.repository import InMemoryRepository


@pytest.fixture
def make_ctx(tmp_path: Path):
    def factory(overrides=None, repo=None, **env):
        values = {"storage_root": str(tmp_path / "storage"), "provider_poll_interval_seconds": 0.01, **env}
        return build_context(Settings(**values), repo or InMemoryRepository(), overrides)

    return factory


@pytest.fixture
def ctx(make_ctx):
    return make_ctx()
