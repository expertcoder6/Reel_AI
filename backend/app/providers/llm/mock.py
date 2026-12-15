from __future__ import annotations

import math

from app.providers.base import Capabilities, LLMProvider, ProviderInfo
from app.schemas.storyboard import Storyboard, StoryboardScene


class MockLLM(LLMProvider):
    """Deterministic storyboard built from the brief. No network."""

    def __init__(self):
        self.info = ProviderInfo("mock_llm", "llm", "mock", "free",
                                 Capabilities(("storyboard", "rewrite_scene")), verification="mock")

    def generate_storyboard(self, brief: dict) -> Storyboard:
        total = float(brief["target_duration_seconds"])
        longest = float(brief.get("max_scene_duration_seconds", 12))
        count = max(2 if brief["video_type"] == "mixed" else 1, math.ceil(total / min(5, longest)))
        count = min(count, int(brief.get("max_scenes", 20)))
        duration = max(2.0, round(total / count, 2))
        topic = (brief.get("prompt") or brief.get("script") or "your idea").strip()[:120]
        words = (brief.get("script") or "").split()
        scenes = []
        for i in range(count):
            kind = brief["video_type"]
            if kind == "mixed":
                kind = "cinematic" if i % 2 == 0 else "presenter"
            if words:
                size = math.ceil(len(words) / count)
                speech = " ".join(words[i * size:(i + 1) * size])
            else:
                speech = f"This is mock narration for part {i + 1}."
            if kind == "presenter" and not speech:
                speech = "Thanks for watching."
            scenes.append(StoryboardScene(
                scene_number=i + 1, scene_type=kind, duration_seconds=duration,
                visual_prompt=f"{brief.get('style', 'cinematic')} shot {i + 1}: {topic}",
                camera_movement="slow dolly in", voiceover_text=speech, transition="fade"))
        return Storyboard(title=brief.get("title") or "Mock video", concept=topic,
                          video_type=brief["video_type"], language=brief["language"],
                          target_duration_seconds=total, scenes=scenes)

    def rewrite_scene(self, scene: StoryboardScene, instruction: str) -> str:
        return f"{scene.visual_prompt} ({instruction or 'alternative take'})"[:2000]
