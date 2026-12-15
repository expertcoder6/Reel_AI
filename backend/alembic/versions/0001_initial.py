"""Initial schema.

Revision ID: 0001
"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "app" / "db" / "schema_0001.sql"


def upgrade() -> None:
    for statement in SQL.read_text().split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    for table in ("app_settings", "job_events", "provider_usage", "provider_calls", "assets",
                  "scenes", "storyboards", "generation_jobs", "projects"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
