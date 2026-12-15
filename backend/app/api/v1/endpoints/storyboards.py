from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import enqueue, get_context, rate_limit
from app.container import Context
from app.schemas.records import StoryboardRecord
from app.schemas.responses import JobOut, job_out
from app.services import project_service as svc

router = APIRouter(prefix="/projects/{project_id}", tags=["storyboard"])


class StoryboardPatch(BaseModel):
    content: dict[str, Any]


class Approval(BaseModel):
    version: int | None = None


class Rewrite(BaseModel):
    instruction: str = Field(default="", max_length=500)


@router.post("/generate-script", status_code=202, response_model=JobOut, dependencies=[Depends(rate_limit)])
def generate_script(project_id: str, ctx: Context = Depends(get_context)):
    job = svc.generate_script(ctx, project_id)
    enqueue(job.id)
    return job_out(job)


@router.get("/storyboard", response_model=StoryboardRecord)
def show(project_id: str, ctx: Context = Depends(get_context)):
    return svc.latest_storyboard(ctx, project_id)


@router.patch("/storyboard", response_model=StoryboardRecord)
def patch(project_id: str, data: StoryboardPatch, ctx: Context = Depends(get_context)):
    return svc.save_storyboard(ctx, project_id, data.content)


@router.post("/storyboard/scenes/{scene_number}/rewrite", response_model=StoryboardRecord,
             dependencies=[Depends(rate_limit)])
def rewrite(project_id: str, scene_number: int, data: Rewrite, ctx: Context = Depends(get_context)):
    return svc.rewrite_prompt(ctx, project_id, scene_number, data.instruction)


@router.post("/storyboard/approve", status_code=202, response_model=JobOut,
             dependencies=[Depends(rate_limit)])
def approve(project_id: str, data: Approval | None = None, ctx: Context = Depends(get_context)):
    job = svc.approve_storyboard(ctx, project_id, data.version if data else None)
    enqueue(job.id)
    return job_out(job)
