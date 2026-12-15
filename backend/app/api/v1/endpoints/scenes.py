from fastapi import APIRouter, Depends

from app.api.deps import enqueue, get_context, rate_limit
from app.container import Context
from app.schemas.project import SceneUpdate
from app.schemas.records import Project
from app.schemas.responses import JobOut, SceneOut, job_out
from app.services import project_service as svc

router = APIRouter(tags=["scenes"])


@router.get("/projects/{project_id}/scenes", response_model=list[SceneOut])
def index(project_id: str, ctx: Context = Depends(get_context)):
    ctx.repo.get(Project, project_id)
    return [SceneOut.model_validate(s) for s in svc.project_scenes(ctx, project_id)]


@router.patch("/scenes/{scene_id}", response_model=SceneOut)
def patch(scene_id: str, data: SceneUpdate, ctx: Context = Depends(get_context)):
    return SceneOut.model_validate(svc.update_scene(ctx, scene_id, data))


@router.post("/scenes/{scene_id}/regenerate", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def regenerate(scene_id: str, ctx: Context = Depends(get_context)):
    job = svc.regenerate_scene(ctx, scene_id)
    enqueue(job.id)
    return job_out(job)


@router.post("/scenes/{scene_id}/cancel", response_model=SceneOut)
def cancel(scene_id: str, ctx: Context = Depends(get_context)):
    return SceneOut.model_validate(svc.cancel_scene(ctx, scene_id))
