import json
import subprocess

from app.media.ffmpeg import FFmpeg


def test_ffprobe_reads_stream_timing_and_audio_format(tmp_path, monkeypatch):
    path = tmp_path / "final.mp4"
    path.write_bytes(b"media")
    payload = {
        "format": {"duration": "5.000"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 480, "height": 854,
             "duration": "5.000", "start_time": "0.000", "avg_frame_rate": "30/1"},
            {"codec_type": "audio", "codec_name": "aac", "duration": "5.000",
             "start_time": "0.000", "sample_rate": "48000", "channels": 2},
        ],
    }
    ff = FFmpeg()
    monkeypatch.setattr(ff, "_exec", lambda argv: subprocess.CompletedProcess(
        argv, 0, stdout=json.dumps(payload), stderr=""))

    info = ff.probe(path)

    assert info.video_duration == 5
    assert info.video_start_time == info.audio_start_time == 0
    assert info.frame_rate == 30
    assert info.sample_rate == 48000 and info.audio_channels == 2


def test_ffprobe_treats_unavailable_stream_metadata_as_unknown(tmp_path, monkeypatch):
    path = tmp_path / "partial.mp4"
    path.write_bytes(b"media")
    payload = {"format": {"duration": "5.000"}, "streams": [
        {"codec_type": "video", "codec_name": "h264", "width": 480, "height": 854,
         "start_time": "N/A", "avg_frame_rate": "N/A"},
        {"codec_type": "audio", "codec_name": "aac", "start_time": "N/A",
         "sample_rate": "N/A", "channels": "N/A"},
    ]}
    ff = FFmpeg()
    monkeypatch.setattr(ff, "_exec", lambda argv: subprocess.CompletedProcess(
        argv, 0, stdout=json.dumps(payload), stderr=""))

    info = ff.probe(path)

    assert info.video_start_time is None and info.audio_start_time is None
    assert info.frame_rate is None and info.sample_rate is None and info.audio_channels is None
