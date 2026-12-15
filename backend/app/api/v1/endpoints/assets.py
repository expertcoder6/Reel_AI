from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.api.deps import get_context
from app.container import Context
from app.core.exceptions import AppError
from app.schemas.records import Asset, Project
from app.schemas.responses import AssetOut, asset_out

router = APIRouter(tags=["assets"])


@router.get("/projects/{project_id}/assets", response_model=list[AssetOut])
def index(project_id: str, ctx: Context = Depends(get_context)):
    ctx.repo.get(Project, project_id)
    return [asset_out(a) for a in ctx.repo.list(Asset, project_id=project_id)]


@router.get("/assets/{asset_id}/download")
def download(asset_id: str, inline: bool = False, ctx: Context = Depends(get_context)):
    asset = ctx.repo.get(Asset, asset_id)
    path = ctx.storage.path(asset.storage_key)
    if not path.is_file():
        raise AppError("NOT_FOUND", "The file is no longer in storage.")
    return FileResponse(path, media_type=asset.mime_type, filename=asset.file_name,
                        content_disposition_type="inline" if inline else "attachment",
                        headers={"X-Content-Type-Options": "nosniff"})
