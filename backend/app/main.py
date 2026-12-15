import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.endpoints import health
from app.api.v1.router import router
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import configure_logging

log = logging.getLogger(__name__)


def report_configuration(settings) -> None:
    """Name missing variables at startup. Mock mode needs none."""
    names = {"llm": {"gemini": "gemini"}, "video": {"agnes": "agnes_video", "byteplus": "byteplus_video"},
             "image": {"agnes": "agnes_image", "byteplus": "byteplus_image"},
             "avatar": {"magic_hour": "magic_hour"}, "speech": {"elevenlabs": "elevenlabs"}}
    for kind, options in names.items():
        selected = getattr(settings, f"{kind}_provider")
        missing = settings.missing_for(options.get(selected, ""))
        if missing:
            log.warning("%s provider '%s' is not configured; missing: %s", kind, selected, ", ".join(missing))


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.app_debug)
    report_configuration(settings)
    app = FastAPI(title=settings.app_name, version="1.0.0")
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                       allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Content-Type", "Idempotency-Key"])

    @app.exception_handler(AppError)
    def app_error(_: Request, exc: AppError):
        return JSONResponse(exc.as_dict(), status_code=exc.http_status)

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(AppError("VALIDATION_ERROR", details={"fields": fields}).as_dict(), status_code=422)

    @app.exception_handler(Exception)
    def unexpected(_: Request, exc: Exception):
        log.exception("Unhandled error")
        return JSONResponse(AppError("INTERNAL_ERROR").as_dict(), status_code=500)

    app.include_router(health.router)
    app.include_router(router)
    return app


app = create_app()
