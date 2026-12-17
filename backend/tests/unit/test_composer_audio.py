from pathlib import Path

import pytest

from app.core.exceptions import AppError
from app.media.composer import Composer, CompositionOptions, SceneInput
from app.media.ffmpeg import MediaInfo


class RecordingFFmpeg:
    def __init__(self, durations=None, audio_stream_count=1):
        self.durations = durations or {}
        self.audio_stream_count = audio_stream_count
        self.video_start_time = 0.0
        self.audio_start_time = 0.0
        self.calls = []

    def probe(self, path):
        name = Path(path).name
        duration = self.durations.get(name, 5.0)
        return MediaInfo(duration, 640, 360, True, True, "h264", "aac",
                         self.audio_stream_count, duration, duration, self.video_start_time,
                         self.audio_start_time, 30.0, 48000, 2)

    def run(self, *args, **kwargs):
        self.calls.append((args, kwargs))

    def verify_decodes(self, path):
        return None

    def has_filter(self, name):
        return False


def test_tts_is_the_only_scene_voice_and_full_voice_duration_is_kept(tmp_path):
    ff = RecordingFFmpeg({"narration.mp3": 6.0, "scene.mp4": 5.0})
    composer = Composer(ff)
    scene = SceneInput(clip=tmp_path / "scene.mp4", duration=5,
                       narration=tmp_path / "narration.mp3", keep_clip_audio=True)
    length = composer.scene_length(scene)
    assert length == pytest.approx(6.3)

    composer._normalise(scene, tmp_path / "part.mp4", length, CompositionOptions(640, 360))
    args = ff.calls[0][0]
    graph = args[args.index("-filter_complex") + 1]
    assert "[1:a:0]" in graph
    assert "[0:a:0]" not in graph
    assert "amix" not in graph
    assert args[args.index("-t") + 1] == "6.300"


def test_presenter_scene_duration_tracks_complete_narration(tmp_path):
    ff = RecordingFFmpeg({"narration.mp3": 6.0, "scene.mp4": 5.0})
    scene = SceneInput(clip=tmp_path / "scene.mp4", duration=10,
                       narration=tmp_path / "narration.mp3", fit_to_narration=True)

    assert Composer(ff).scene_length(scene) == pytest.approx(6.0)


def test_final_validator_rejects_multiple_audio_streams(tmp_path):
    ff = RecordingFFmpeg(audio_stream_count=2)
    with pytest.raises(AppError, match="exactly one"):
        Composer(ff).validate_final(tmp_path / "unused.mp4", 640, 360, 5)


def test_final_validator_rejects_audio_video_start_offset(tmp_path):
    ff = RecordingFFmpeg()
    ff.audio_start_time = 0.2
    with pytest.raises(AppError, match="start in sync"):
        Composer(ff).validate_final(tmp_path / "unused.mp4", 640, 360, 5)
