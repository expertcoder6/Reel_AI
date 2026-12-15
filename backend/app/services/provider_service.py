"""Capability registry view. Reports variable names, never values."""
from __future__ import annotations

from dataclasses import asdict

from app.container import Context
from app.providers.base import ProviderInfo
from app.providers.registry import KINDS
from app.schemas.records import ProviderCall
from app.services.quota_service import provider_status


def _verification(ctx: Context, info: ProviderInfo) -> str:
    if info.is_mock:
        return info.verification
    calls = ctx.repo.list(ProviderCall, provider=info.name)
    if not calls:
        return info.verification
    call = calls[-1]
    return (f"Last recorded call: {call.operation} {call.status} at {call.created_at.isoformat()} "
            "(historical; does not validate current credentials)")


def describe_all(ctx: Context) -> list[dict]:
    out: list[dict] = []
    for kind in KINDS:
        provider = ctx.providers.get(kind)
        if provider is None:
            out.append({"kind": kind, "name": "none", "status": "unsupported", "capabilities": None,
                        "missing": [], "model": "", "billing": "", "verification": ""})
            continue
        info = provider.info
        out.append({"kind": kind, "name": info.name, "model": info.model, "billing": info.billing,
                    "status": provider_status(ctx, provider), "missing": info.missing,
                    "capabilities": asdict(info.capabilities), "verification": _verification(ctx, info)})
    return out


def capabilities(ctx: Context) -> dict:
    """What the create-project form may offer for the selected providers."""
    video = ctx.providers.get("video").info.capabilities
    avatar = ctx.providers.get("avatar").info.capabilities
    limits = ctx.runtime()
    return {
        "aspect_ratios": list(video.aspect_ratios),
        "resolutions": {"cinematic": list(video.resolutions), "presenter": list(avatar.resolutions),
                        "mixed": [r for r in video.resolutions if r in avatar.resolutions]},
        "max_duration": limits["max_video_duration_seconds"],
        "max_upload_mb": ctx.settings.max_upload_size_mb,
        "reference_images": video.reference_images,
        "languages": ["English", "Hindi", "Spanish", "French", "German"],
        "styles": ["cinematic", "photorealistic", "documentary", "3D animation", "flat illustration"],
    }
