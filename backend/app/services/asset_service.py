from __future__ import annotations

import mimetypes
import tempfile
from pathlib import Path

from app.container import Context
from app.core.exceptions import AppError
from app.schemas.records import Asset, Project, new_id

FOLDERS = {"reference_image": "references", "presenter_image": "images", "music": "uploads",
           "scene_clip": "scenes", "lip_sync_video": "scenes", "narration": "audio", "subtitles": "subtitles",
           "storyboard": "exports", "metadata": "exports", "final_video": "exports"}
IMAGE_ROLES = ("reference_image", "presenter_image")


def add_asset(ctx: Context, project_id: str, asset_type: str, source: Path, *, scene_id: str | None = None,
              provider: str = "upload", file_name: str | None = None, metadata: dict | None = None) -> Asset:
    asset_id = new_id()
    suffix = source.suffix.lower()
    key = f"{FOLDERS[asset_type]}/{project_id}/{asset_id}{suffix}"
    media = suffix not in (".json", ".srt")
    info = ctx.ff.probe(source) if media else None
    size = ctx.storage.put_file(source, key)
    mime = mimetypes.types_map.get(suffix) or {".srt": "application/x-subrip"}.get(suffix,
                                                                           "application/octet-stream")
    still = mime.startswith("image/")
    return ctx.repo.add(Asset(
        id=asset_id, project_id=project_id, scene_id=scene_id, asset_type=asset_type, storage_key=key,
        file_name=file_name or f"{asset_type}{suffix}", mime_type=mime, file_size=size,
        duration=info.duration if info and not still else None,
        width=info.width if info else None, height=info.height if info else None,
        provider=provider, metadata_json=metadata or {}))


def sniff(data: bytes) -> str | None:
    """Identify an upload by content, not by its claimed name or MIME type."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data.startswith(b"ID3") or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    if data[4:8] == b"ftyp" and data[8:11] in (b"M4A", b"mp4", b"iso"):
        return ".m4a"
    return None


def save_upload(ctx: Context, project_id: str, role: str, data: bytes, rights_confirmed: bool) -> Asset:
    ctx.repo.get(Project, project_id)
    if role not in (*IMAGE_ROLES, "music"):
        raise AppError("UPLOAD_REJECTED", "Unknown upload role.")
    if not rights_confirmed:
        raise AppError("UPLOAD_REJECTED", "Confirm you have permission to use this file, "
                                          "including any person's likeness or voice.")
    if len(data) > ctx.settings.max_upload_size_mb * 1024 * 1024:
        raise AppError("UPLOAD_REJECTED", "The file is too large.")
    suffix = sniff(data)
    allowed = (".png", ".jpg", ".webp") if role in IMAGE_ROLES else (".wav", ".mp3", ".m4a")
    if suffix not in allowed:
        raise AppError("UPLOAD_REJECTED", f"Allowed types for this upload: {', '.join(allowed)}")
    if len(ctx.repo.list(Asset, project_id=project_id, asset_type=role)) >= 5:
        raise AppError("UPLOAD_REJECTED", "At most 5 files of each kind per project.")
    with tempfile.TemporaryDirectory(dir=ctx.tmp) as folder:
        source = Path(folder) / f"upload{suffix}"
        source.write_bytes(data)
        try:
            ctx.ff.verify_decodes(source)  # a valid header is not enough
            return add_asset(ctx, project_id, role, source)
        except AppError as exc:
            raise AppError("UPLOAD_REJECTED", "The file is corrupted or unreadable.") from exc
