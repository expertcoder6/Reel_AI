"""Local FFmpeg fixtures for mock providers. Outputs are obviously synthetic test media."""
from __future__ import annotations

import base64
import hashlib
import json

from app.media.composer import target_size
from app.media.ffmpeg import FFmpeg


def colour(seed: str) -> str:
    return "0x" + hashlib.sha256(seed.encode()).hexdigest()[:6]


def encode_task(payload: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def decode_task(task_id: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(task_id.encode()))


def render_image(ff: FFmpeg, seed: str, aspect: str, out) -> None:
    w, h = target_size(aspect, "480p")
    ff.run("-f", "lavfi", "-i", f"color=c={colour(seed)}:s={w}x{h}", "-frames:v", "1", str(out))


def render_clip(ff: FFmpeg, seed: str, aspect: str, resolution: str, duration: float, out) -> None:
    w, h = target_size(aspect, resolution)
    box = f"drawbox=x='mod(t*{w // 4},{w})':y={h // 2 - h // 10}:w={w // 10}:h={h // 5}:color=white@0.8:t=fill"
    ff.run("-f", "lavfi", "-i", f"color=c={colour(seed)}:s={w}x{h}:r=24:d={duration:.3f}",
           "-vf", box, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out))
