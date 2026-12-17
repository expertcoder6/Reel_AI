"""Limits can be tightened or relaxed here; paid usage and secrets are environment-only."""
from __future__ import annotations

from app.container import Context
from app.schemas.project import SettingsUpdate
from app.schemas.records import AppSetting
from app.services.project_service import lip_sync_configuration


def read_settings(ctx: Context) -> dict:
    return {**ctx.runtime(),
            "magic_hour_lip_sync": lip_sync_configuration(ctx),
            "enable_paid_providers": ctx.settings.enable_paid_providers,
            "require_paid_generation_approval": ctx.settings.require_paid_generation_approval,
            "allow_automatic_paid_fallback": False}


def write_settings(ctx: Context, data: SettingsUpdate) -> dict:
    rows = ctx.repo.list(AppSetting, key="runtime")
    value = {**(rows[-1].value_json if rows else {}), **data.model_dump(exclude_none=True)}
    if rows:
        ctx.repo.update(AppSetting, rows[-1].id, value_json=value)
    else:
        ctx.repo.add(AppSetting(key="runtime", value_json=value))
    return read_settings(ctx)
