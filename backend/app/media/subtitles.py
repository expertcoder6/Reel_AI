from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def _timestamp(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def split_cues(text: str, start: float, duration: float, max_chars: int = 60) -> list[Cue]:
    """Split narration into short cues, timed in proportion to their length."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text or duration <= 0:
        return []
    chunks, line = [], ""
    for word in text.split(" "):
        if line and len(line) + len(word) + 1 > max_chars:
            chunks.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    chunks.append(line)
    total = sum(len(c) for c in chunks)
    cues, cursor = [], start
    for chunk in chunks:
        end = cursor + duration * len(chunk) / total
        cues.append(Cue(cursor, end, chunk))
        cursor = end
    return cues


def to_srt(cues: list[Cue]) -> str:
    return "".join(f"{i}\n{_timestamp(c.start)} --> {_timestamp(c.end)}\n{c.text}\n\n"
                   for i, c in enumerate(cues, start=1))
