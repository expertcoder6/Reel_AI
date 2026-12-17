"""Final composition: normalise each scene, concatenate, mix music, add subtitles."""
from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import AppError
from app.media.ffmpeg import FFmpeg, MediaInfo
from app.media.subtitles import Cue, split_cues, to_srt

FPS = 30
SAMPLE_RATE = 48000
_SHORT_SIDE = {"480p": 480, "720p": 720, "1080p": 1080}


def target_size(aspect_ratio: str, resolution: str) -> tuple[int, int]:
    short = _SHORT_SIDE[resolution]
    w, h = (int(x) for x in aspect_ratio.split(":"))
    long = round(short * max(w, h) / min(w, h) / 2) * 2
    if w == h:
        return short, short
    return (long, short) if w > h else (short, long)


@dataclass
class SceneInput:
    clip: Path
    duration: float
    narration: Path | None = None
    text: str = ""
    transition: str = "cut"
    keep_clip_audio: bool = False  # preserve native audio only when narration is absent
    fit_to_narration: bool = False  # talking-photo scenes follow the approved speech duration
    cues: list[Cue] | None = None  # relative timings, e.g. from Whisper


@dataclass
class CompositionOptions:
    width: int
    height: int
    narration_volume: float = 1.0
    music: Path | None = None
    music_volume: float = 0.15
    subtitles: bool = True


class Composer:
    def __init__(self, ffmpeg: FFmpeg):
        self.ff = ffmpeg

    def scene_length(self, scene: SceneInput) -> float:
        if scene.narration:
            narration_duration = self.ff.probe(scene.narration).duration
            if scene.fit_to_narration:
                return narration_duration
            # Do not let a shorter provider clip truncate independent TTS. The video
            # is padded to match and the narration gets a small trailing visual hold.
            return max(scene.duration, narration_duration + 0.3)
        if scene.keep_clip_audio:
            return self.ff.probe(scene.clip).duration
        return scene.duration

    def _normalise(self, scene: SceneInput, out: Path, length: float, opt: CompositionOptions) -> None:
        info = self.ff.probe(scene.clip)
        w, h = opt.width, opt.height
        video = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                 f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},"
                 f"tpad=stop_mode=clone:stop_duration={length:.3f},trim=duration={length:.3f},"
                 "setpts=PTS-STARTPTS,format=yuv420p")
        audio = (f"aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,apad,"
                 f"atrim=duration={length:.3f},asetpts=PTS-STARTPTS")
        audio_fade = ""
        if scene.transition == "fade":
            fade = min(0.35, length / 4)
            video += f",fade=t=in:st=0:d={fade},fade=t=out:st={length - fade:.3f}:d={fade}"
            audio_fade = f",afade=t=in:st=0:d=0.05,afade=t=out:st={length - 0.05:.3f}:d=0.05"

        args = ["-i", str(scene.clip)]
        if scene.narration:
            # Narration is the sole voice source. Never mix provider-native speech
            # or audio into it; optional background music is mixed later, separately.
            args += ["-i", str(scene.narration)]
            audio_graph = f"[1:a:0]{audio},volume={opt.narration_volume}{audio_fade}[a]"
        elif scene.keep_clip_audio:
            if not info.has_audio:
                raise AppError("MEDIA_INVALID", "A generated clip has no audio track.")
            audio_graph = f"[0:a:0]{audio},volume={opt.narration_volume}{audio_fade}[a]"
        else:
            args += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
            audio_graph = f"[1:a:0]{audio}{audio_fade}[a]"
        self.ff.run(*args, "-filter_complex", f"[0:v:0]{video}[v];{audio_graph}",
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE),
                    "-t", f"{length:.3f}", str(out))

    def compose(self, scenes: list[SceneInput], out: Path, work: Path, opt: CompositionOptions,
                on_step: Callable[[str], None] = lambda _: None) -> tuple[Path | None, float]:
        """Return (subtitle file or None, expected duration)."""
        if not scenes:
            raise AppError("MEDIA_INVALID", "There are no scenes to compose.")
        work.mkdir(parents=True, exist_ok=True)
        cues: list[Cue] = []
        parts: list[Path] = []
        cursor = 0.0
        for index, scene in enumerate(scenes):
            on_step(f"Normalising scene {index + 1} of {len(scenes)}")
            length = self.scene_length(scene)
            part = work / f"part_{index:03}.mp4"
            self._normalise(scene, part, length, opt)
            real = self.ff.probe(part).duration
            if scene.cues:
                cues += [Cue(cursor + c.start, cursor + min(c.end, real), c.text) for c in scene.cues]
            elif scene.text:
                speech = scene.narration or (scene.clip if scene.keep_clip_audio else None)
                spoken = min(real, self.ff.probe(speech).duration) if speech else real
                cues += split_cues(scene.text, cursor, spoken)
            cursor += real
            parts.append(part)

        on_step("Joining scenes")
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in parts))
        joined = work / "joined.mp4"
        self.ff.run("-f", "concat", "-safe", "0", "-i", listing.name, "-c", "copy", joined.name, cwd=work)

        if opt.music:
            on_step("Mixing background music")
            mixed = work / "mixed.mp4"
            fade = min(1.5, cursor / 4)
            graph = (f"[1:a]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,"
                     f"atrim=duration={cursor:.3f},volume={opt.music_volume},"
                     f"afade=t=in:d={fade:.2f},afade=t=out:st={cursor - fade:.3f}:d={fade:.2f}[m];"
                     "[0:a][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]")
            self.ff.run("-i", str(joined), "-stream_loop", "-1", "-i", str(opt.music),
                        "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k", "-t", f"{cursor:.3f}", str(mixed))
            joined = mixed

        srt: Path | None = None
        out.parent.mkdir(parents=True, exist_ok=True)
        if opt.subtitles and cues:
            on_step("Adding subtitles")
            srt = work / "subtitles.srt"
            srt.write_text(to_srt(cues), encoding="utf-8")
        if srt and self.ff.has_filter("subtitles"):
            self.ff.run("-i", str(joined.resolve()), "-vf", "subtitles=subtitles.srt",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "copy",
                        "-movflags", "+faststart", str(out.resolve()), cwd=work)
        elif srt:  # no libass: embed a selectable subtitle track instead
            self.ff.run("-i", str(joined), "-i", str(srt), "-map", "0", "-map", "1", "-c", "copy",
                        "-c:s", "mov_text", "-movflags", "+faststart", str(out))
        else:
            self.ff.run("-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(out))
        return srt, cursor

    def validate_final(self, path: Path, width: int, height: int, expected: float) -> MediaInfo:
        info = self.ff.probe(path)
        if not (info.has_video and info.has_audio):
            raise AppError("MEDIA_INVALID", "The final video lacks a video or audio stream.")
        if info.audio_stream_count != 1:
            raise AppError("MEDIA_INVALID", "The final video must contain exactly one mixed audio stream.")
        if (info.width, info.height) != (width, height):
            raise AppError("MEDIA_INVALID", "The final video has the wrong dimensions.")
        if info.video_codec != "h264" or info.audio_codec != "aac":
            raise AppError("MEDIA_INVALID", "The final video must use H.264 video and AAC audio.")
        if info.frame_rate is None or abs(info.frame_rate - FPS) > 0.01:
            raise AppError("MEDIA_INVALID", "The final video has an unexpected frame rate.")
        if info.sample_rate != SAMPLE_RATE or info.audio_channels != 2:
            raise AppError("MEDIA_INVALID", "Final audio must be 48 kHz stereo.")
        if (info.video_start_time is None or info.audio_start_time is None
                or abs(info.video_start_time) > 0.05 or abs(info.audio_start_time) > 0.05
                or abs(info.video_start_time - info.audio_start_time) > 0.05):
            raise AppError("MEDIA_INVALID", "Final audio and video do not start in sync.")
        if abs(info.duration - expected) > max(0.75, expected * 0.03):
            raise AppError("MEDIA_INVALID", "The final video duration is unexpected.")
        if info.video_duration is None or abs(info.video_duration - expected) > max(0.75, expected * 0.03):
            raise AppError("MEDIA_INVALID", "The final video stream duration is unexpected.")
        if info.audio_duration is None or abs(info.audio_duration - expected) > max(0.75, expected * 0.03):
            raise AppError("MEDIA_INVALID", "The final audio duration is unexpected.")
        self.ff.verify_decodes(path)
        return info


def clean_workdir(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
