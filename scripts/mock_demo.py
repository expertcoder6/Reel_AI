#!/usr/bin/env python3
"""Run the whole mock pipeline without Docker, database or API keys.

Needs: Python 3.12+, pydantic, httpx, FFmpeg.   Usage: python scripts/mock_demo.py [output.mp4]
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.agents.pipeline import Pipeline  # noqa: E402
from app.container import build_context  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.repository import InMemoryRepository  # noqa: E402
from app.schemas.project import ProjectCreate  # noqa: E402
from app.schemas.records import Asset, JobEvent  # noqa: E402
from app.services import project_service as svc  # noqa: E402


def main() -> int:
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "reel-mock-demo.mp4")
    with tempfile.TemporaryDirectory() as folder:
        ctx = build_context(Settings(storage_root=folder), InMemoryRepository())
        project, job = svc.create_project(ctx, ProjectCreate(
            title="Morning coffee", prompt="A short advert for fresh morning coffee",
            video_type="mixed", target_duration=15, resolution="720p"))
        pipeline = Pipeline(ctx)
        pipeline.drive(job.id)
        svc.approve_storyboard(ctx, project.id)  # the demo approves automatically
        job = pipeline.drive(job.id)
        for event in ctx.repo.list(JobEvent, job_id=job.id):
            print(f"{event.to_status:30} {event.message}")
        if job.status != "COMPLETED":
            return 1
        final = ctx.repo.list(Asset, project_id=project.id, asset_type="final_video")[-1]
        shutil.copyfile(ctx.storage.path(final.storage_key), output)
        print(f"\nWrote {output} ({final.width}x{final.height}, {final.duration:.1f}s). Synthetic mock media.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
