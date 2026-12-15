from fastapi import APIRouter

from app.api.v1.endpoints import assets, jobs, projects, providers, scenes, settings, storyboards

router = APIRouter(prefix="/api/v1")
for module in (projects, storyboards, scenes, jobs, assets, providers, settings):
    router.include_router(module.router)
