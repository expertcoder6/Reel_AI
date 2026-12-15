import redis
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import get_context
from app.container import Context

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
def ready(ctx: Context = Depends(get_context)):
    def database():
        with ctx.repo.engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM projects LIMIT 1"))

    checks = {}
    for name, check in (("database", database),
                        ("redis", lambda: redis.from_url(ctx.settings.redis_url, socket_timeout=2).ping()),
                        ("ffmpeg", lambda: ctx.ff.run("-version"))):
        try:
            check()
            checks[name] = "ok"
        except Exception:
            checks[name] = "unavailable"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if healthy else "degraded", "checks": checks},
                        status_code=200 if healthy else 503)
