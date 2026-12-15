from fastapi import APIRouter, Depends

from app.api.deps import get_context
from app.container import Context
from app.schemas.project import SettingsUpdate
from app.services.settings_service import read_settings, write_settings

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
def show(ctx: Context = Depends(get_context)) -> dict:
    return read_settings(ctx)


@router.patch("")
def patch(data: SettingsUpdate, ctx: Context = Depends(get_context)) -> dict:
    return write_settings(ctx, data)
