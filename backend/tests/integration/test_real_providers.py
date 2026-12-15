"""Opt-in checks against real APIs: RUN_REAL_PROVIDER_TESTS=1 pytest -m real_provider

Connection checks do not generate content. The generation test may use credits.
"""
import os

import pytest

from app.core.config import Settings

pytestmark = [pytest.mark.real_provider,
              pytest.mark.skipif(os.getenv("RUN_REAL_PROVIDER_TESTS") != "1",
                                 reason="real provider tests are opt-in")]


@pytest.mark.parametrize("kind", ["llm", "speech"])
def test_connection(make_ctx, kind):
    ctx = make_ctx()
    ctx.settings = Settings.from_env()
    ctx.providers.__init__(ctx.settings, ctx.ff, ctx.tmp)
    provider = ctx.providers.get(kind)
    if provider.info.is_mock or provider.info.missing:
        pytest.skip(f"{kind} is not configured with a real provider")
    assert provider.check_connection()


def test_gemini_storyboard():
    settings = Settings.from_env()
    if settings.missing_for("gemini"):
        pytest.skip("Gemini is not configured")
    from app.providers.llm.gemini import GeminiLLM

    board = GeminiLLM(settings).generate_storyboard({
        "prompt": "A 10 second coffee advert", "video_type": "cinematic", "language": "English",
        "target_duration_seconds": 10})
    assert board.scenes
