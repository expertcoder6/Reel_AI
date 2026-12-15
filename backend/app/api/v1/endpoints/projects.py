from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile

from app.api.deps import enqueue, get_context, rate_limit
from app.container import Context
from app.schemas.project import ProjectCreate, ProjectUpdate
from app.schemas.records import Asset, Project
from app.schemas.responses import AssetOut, ProjectCreated, ProjectDetail, ProjectPage, asset_out, job_out
from app.services import project_service as svc
from app.services.asset_service import save_upload

router = APIRouter(prefix="/projects", tags=["projects"])


def detail(ctx: Context, project: Project) -> ProjectDetail:
    job = svc.latest_job(ctx, project.id)
    finals = [a for a in ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")
              if a.metadata_json.get("validated")]
    return ProjectDetail(project=project.model_dump(), job=job_out(job) if job else None,
                         final_asset=asset_out(finals[-1]) if finals else None)


@router.post("", status_code=201, response_model=ProjectCreated, dependencies=[Depends(rate_limit)])
def create(data: ProjectCreate, ctx: Context = Depends(get_context),
           idempotency_key: str | None = Header(default=None, max_length=100)):
    project, job = svc.create_project(ctx, data, idempotency_key)
    enqueue(job.id)
    return ProjectCreated(project_id=project.id, job_id=job.id)


@router.get("", response_model=ProjectPage)
def index(ctx: Context = Depends(get_context), limit: int = Query(20, ge=1, le=100),
          offset: int = Query(0, ge=0)):
    rows = list(reversed(ctx.repo.list(Project)))
    return ProjectPage(items=[detail(ctx, p) for p in rows[offset:offset + limit]],
                       total=len(rows), limit=limit, offset=offset)


@router.get("/{project_id}", response_model=ProjectDetail)
def show(project_id: str, ctx: Context = Depends(get_context)):
    return detail(ctx, ctx.repo.get(Project, project_id))


@router.patch("/{project_id}", response_model=ProjectDetail)
def patch(project_id: str, data: ProjectUpdate, ctx: Context = Depends(get_context)):
    return detail(ctx, svc.update_project(ctx, project_id, data))


@router.delete("/{project_id}", status_code=204)
def remove(project_id: str, ctx: Context = Depends(get_context)):
    svc.delete_project(ctx, project_id)
    return Response(status_code=204)


@router.post("/{project_id}/uploads", status_code=201, response_model=AssetOut,
             dependencies=[Depends(rate_limit)])
def upload(project_id: str, role: str = Form(...), rights_confirmed: bool = Form(False),
           file: UploadFile = File(...), ctx: Context = Depends(get_context)):
    data = file.file.read(ctx.settings.max_upload_size_mb * 1024 * 1024 + 1)
    return asset_out(save_upload(ctx, project_id, role, data, rights_confirmed))
