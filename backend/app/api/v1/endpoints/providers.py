from fastapi import APIRouter, Depends

from app.api.deps import get_context, rate_limit
from app.container import Context
from app.core.exceptions import AppError
from app.providers.registry import KINDS
from app.schemas.records import ProviderUsage
from app.services.provider_service import capabilities, describe_all

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("")
def index(ctx: Context = Depends(get_context)) -> list[dict]:
    return describe_all(ctx)


@router.get("/capabilities")
def caps(ctx: Context = Depends(get_context)) -> dict:
    return capabilities(ctx)


@router.get("/status")
def status(ctx: Context = Depends(get_context)) -> dict:
    return {"providers": [{k: p[k] for k in ("kind", "name", "status")} for p in describe_all(ctx)],
            "observations": [u.model_dump(mode="json") for u in ctx.repo.list(ProviderUsage)[-50:]]}


@router.post("/{kind}/test", dependencies=[Depends(rate_limit)])
def test_connection(kind: str, ctx: Context = Depends(get_context)) -> dict:
    if kind not in KINDS:
        raise AppError("NOT_FOUND", "Unknown provider kind.")
    provider = ctx.providers.get(kind)
    if provider is None:
        raise AppError("PROVIDER_NOT_CONFIGURED")
    if provider.info.missing:
        raise AppError("PROVIDER_NOT_CONFIGURED", f"Missing: {', '.join(provider.info.missing)}")
    return {"ok": True, "message": provider.check_connection()}
