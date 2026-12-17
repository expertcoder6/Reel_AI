import pytest
from pydantic import ValidationError

from app.agents.pipeline import Pipeline
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import redact
from app.core.security import SlidingWindowLimiter, assert_public_https_url
from app.media.composer import target_size
from app.media.subtitles import split_cues, to_srt
from app.schemas.project import ProjectCreate
from app.schemas.records import Project, Scene
from app.schemas.states import JobStatus as S
from app.schemas.states import can_transition
from app.schemas.storyboard import Storyboard
from app.services.asset_service import FOLDERS, save_upload, sniff


def board(**kw):
    scene = {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5, "visual_prompt": "a cup"}
    data = {"title": "t", "video_type": "cinematic", "language": "English",
            "target_duration_seconds": 5, "scenes": [scene], **kw}
    return Storyboard.model_validate(data)


def test_config_from_env_defaults_to_mock_and_no_paid():
    settings = Settings.from_env({"MAX_PROVIDER_RETRIES": "", "AGNES_COST_PER_SECOND": ""})
    assert settings.video_provider == "mock" and settings.enable_paid_providers is False
    assert settings.max_provider_retries == 2
    assert "AGNES_API_KEY" in settings.missing_for("agnes_video")
    with pytest.raises(ValidationError):
        Settings.from_env({"ALLOW_AUTOMATIC_PAID_FALLBACK": "true"})


def test_lip_sync_startup_configuration_rejects_incomplete_enabled_setup():
    disabled = Settings.from_env({})
    disabled.validate_feature_configuration()
    enabled = Settings.from_env({"ENABLE_MAGIC_HOUR_LIP_SYNC": "true",
                                 "VIDEO_PROVIDER": "magic_hour", "AVATAR_PROVIDER": "magic_hour",
                                 "SPEECH_PROVIDER": "elevenlabs", "MAGIC_HOUR_API_KEY": "mh",
                                 "ELEVENLABS_API_KEY": "el", "ELEVENLABS_VOICE_ID": "voice"})
    enabled.validate_feature_configuration()
    with pytest.raises(ValueError, match="VIDEO_PROVIDER must be magic_hour"):
        Settings.from_env({"ENABLE_MAGIC_HOUR_LIP_SYNC": "true"}).validate_feature_configuration()
    missing = Settings.from_env({"ENABLE_MAGIC_HOUR_LIP_SYNC": "true",
                                 "VIDEO_PROVIDER": "magic_hour", "AVATAR_PROVIDER": "magic_hour",
                                 "SPEECH_PROVIDER": "elevenlabs"})
    with pytest.raises(ValueError, match="missing credentials/configuration"):
        missing.validate_feature_configuration()


def test_provider_timeout_phases_are_configurable_and_validated():
    settings = Settings.from_env({"PROVIDER_TIMEOUT_SECONDS": "120",
                                  "PROVIDER_CONNECT_TIMEOUT_SECONDS": "4",
                                  "PROVIDER_READ_TIMEOUT_SECONDS": "90",
                                  "PROVIDER_WRITE_TIMEOUT_SECONDS": "30",
                                  "PROVIDER_POOL_TIMEOUT_SECONDS": "2"})
    assert settings.provider_http_timeout.connect == 4
    assert settings.provider_http_timeout.read == 90
    assert settings.provider_http_timeout.write == 30
    assert settings.provider_http_timeout.pool == 2
    with pytest.raises(ValidationError):
        Settings.from_env({"PROVIDER_CONNECT_TIMEOUT_SECONDS": "0"})


def test_secrets_are_not_serialised_or_logged():
    settings = Settings.from_env({"GEMINI_API_KEY": "sk-very-secret"})
    assert "sk-very-secret" not in repr(settings) + settings.model_dump_json()
    line = "Authorization: Bearer abc123 url=https://x.test/f.mp4?sig=zzz xi-api-key=qqq"
    assert not any(secret in redact(line) for secret in ("abc123", "zzz", "qqq"))


def test_storyboard_schema_validates_scene_order_and_rejects_type_mismatch():
    assert board().scenes[0].scene_number == 1
    assert len(board().scenes[0].scene_id) == 36
    with pytest.raises(ValidationError, match="scene ordering"):
        board(scenes=[{"scene_number": 7, "scene_type": "cinematic", "duration_seconds": 5,
                       "visual_prompt": "a cup"}])
    with pytest.raises(ValidationError):
        board(video_type="presenter")
    with pytest.raises(ValidationError):
        board(scenes=[])
    with pytest.raises(ValueError):
        board().check_limits(max_scenes=1, max_total=3, max_scene=12)


def test_storyboard_duration_must_match_requested_project_duration():
    with pytest.raises(ValueError, match="requested video duration"):
        board().check_target_duration(8)


def test_storyboard_rejects_duplicate_scene_ids():
    first = board().scenes[0].model_dump()
    second = {**first, "scene_number": 2}
    with pytest.raises(ValidationError, match="scene_id values must be unique"):
        board(target_duration_seconds=10, scenes=[first, second])


def test_lip_sync_requires_visible_speaker_and_exact_dialogue():
    scene = {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5,
             "visual_prompt": "A person speaks", "speaker_visible": True,
             "lip_sync_required": True, "voiceover_text": "Hello there."}
    assert board(scenes=[scene]).scenes[0].lip_sync_required
    with pytest.raises(ValidationError, match="visible speaking character"):
        board(scenes=[{**scene, "speaker_visible": False}])
    with pytest.raises(ValidationError, match="Scene 1: lip_sync_required needs spoken dialogue"):
        board(scenes=[{**scene, "voiceover_text": ""}])
    with pytest.raises(ValidationError, match="Talking Photo"):
        board(video_type="presenter", scenes=[{**scene, "scene_type": "presenter"}])


def test_lip_sync_dialogue_is_separate_from_voiceover_and_trimmed():
    scene = {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5,
             "visual_prompt": "A person speaks", "speaker_visible": True,
             "lip_sync_required": True, "voiceover_text": "Narration only", "spoken_dialogue_text": "  "}
    with pytest.raises(ValidationError, match="Scene 1: lip_sync_required needs spoken dialogue"):
        board(scenes=[scene])
    with pytest.raises(ValidationError, match="either spoken dialogue or voice-over"):
        board(scenes=[{**scene, "spoken_dialogue_text": "Hello there."}])
    accepted = board(scenes=[{**scene, "voiceover_text": "", "spoken_dialogue_text": "  Hello there.  "}]).scenes[0]
    assert accepted.spoken_dialogue_text == "Hello there."
    assert accepted.voiceover_text == ""


def test_legacy_lip_sync_storyboard_uses_voiceover_as_dialogue():
    scene = {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5,
             "visual_prompt": "A person speaks", "speaker_visible": True,
             "lip_sync_required": True, "voiceover_text": "Legacy line"}
    migrated = board(scenes=[scene]).scenes[0]
    assert migrated.spoken_dialogue_text == "Legacy line"
    assert migrated.voiceover_text == ""


def test_narration_over_broll_does_not_require_dialogue():
    scene = {"scene_number": 1, "scene_type": "cinematic", "duration_seconds": 5,
             "visual_prompt": "A scenic view", "voiceover_text": "Narration", "speaker_visible": False}
    accepted = board(scenes=[scene]).scenes[0]
    assert accepted.voiceover_text == "Narration" and not accepted.spoken_dialogue_text


def test_lip_sync_output_has_a_valid_storage_folder():
    assert FOLDERS["lip_sync_video"] == "scenes"


def test_project_needs_prompt_or_script():
    with pytest.raises(ValidationError):
        ProjectCreate(title="x")
    with pytest.raises(ValidationError):
        ProjectCreate(title="x", prompt="p", voice_id="../etc")


@pytest.mark.parametrize("old,new,allowed", [
    (S.QUEUED, S.SCRIPT_GENERATING, True), (S.SCRIPT_GENERATING, S.COMPOSING, False),
    (S.SCENE_GENERATING, S.PAUSED_QUOTA, True), (S.COMPLETED, S.CANCELLED, False),
    (S.CANCELLED, S.QUEUED, False), (S.COMPLETED, S.FAILED, False), (S.FAILED, S.QUEUED, True)])
def test_state_machine(old, new, allowed):
    assert can_transition(old, new) is allowed


def test_rate_limiter_window():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 60, clock=lambda: now[0])
    limiter.check("a")
    limiter.check("a")
    with pytest.raises(AppError):
        limiter.check("a")
    now[0] = 61
    limiter.check("a")


@pytest.mark.parametrize("url,ip", [("http://example.com/a", "93.184.216.34"),
                                    ("https://internal/a", "10.0.0.5"),
                                    ("https://meta/a", "169.254.169.254"),
                                    ("https://local/a", "127.0.0.1")])
def test_ssrf_guard(url, ip):
    with pytest.raises(AppError):
        assert_public_https_url(url, resolve=lambda *a: [(0, 0, 0, "", (ip, 443))])


def test_storage_blocks_traversal(ctx):
    for key in ("../x", "/etc/passwd", "a/../../b", "a/b\\c"):
        with pytest.raises(AppError):
            ctx.storage.path(key)
    ctx.storage.put_bytes(b"1", "temp/ok.bin")


def test_subtitles_and_sizes():
    cues = split_cues("word " * 40, 1.0, 8.0)
    assert len(cues) > 1 and cues[0].start == 1.0 and cues[-1].end == pytest.approx(9.0)
    assert to_srt(cues).startswith("1\n00:00:01,000 --> ")
    assert target_size("16:9", "720p") == (1280, 720)


def test_upload_validation(ctx):
    project = ctx.repo.add(__import__("app.schemas.records", fromlist=["Project"]).Project(title="p"))
    assert sniff(b"MZ\x90\x00") is None
    for data, rights in ((b"not an image", True), (b"\x89PNG\r\n\x1a\nbroken", True), (b"x", False)):
        with pytest.raises(AppError) as error:
            save_upload(ctx, project.id, "reference_image", data, rights)
        assert error.value.code == "UPLOAD_REJECTED"


def test_media_validation_rejects_corrupt_files(ctx, tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(AppError):
        ctx.ff.probe(bad)
    with pytest.raises(AppError):
        ctx.ff.probe(tmp_path / "missing.mp4")


def test_visual_validation_rejects_black_and_frozen_video(ctx, tmp_path):
    black = tmp_path / "black.mp4"
    frozen = tmp_path / "frozen.mp4"
    moving = tmp_path / "moving.mp4"
    ctx.ff.run("-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=2",
               "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(black))
    ctx.ff.run("-f", "lavfi", "-i", "color=c=gray:s=160x90:r=10:d=2",
               "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(frozen))
    ctx.ff.run("-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=2",
               "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(moving))
    with pytest.raises(AppError, match="almost entirely black"):
        ctx.ff.verify_visual_quality(black)
    with pytest.raises(AppError, match="almost entirely frozen"):
        ctx.ff.verify_visual_quality(frozen)
    ctx.ff.verify_visual_quality(moving)


def test_scene_prompt_includes_fixed_character_identity():
    project = Project(title="Coffee", style="cinematic")
    scene = Scene(project_id="p", storyboard_id="s", scene_number=1, scene_type="cinematic",
                  duration=5, visual_prompt="Espresso pours into a cup")
    character = "Barista in her 30s with dark curly hair and a green apron"
    prompt = Pipeline._prompt(project, scene, character)
    assert character in prompt
    assert "Do not include visible text, logos, or watermarks." in prompt
