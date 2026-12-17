"""Add reviewed scene direction and explicit lip-sync intent.

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scenes", sa.Column("camera_framing", sa.Text(), nullable=False, server_default=""))
    op.add_column("scenes", sa.Column("character_id", sa.Text(), nullable=False, server_default=""))
    op.add_column("scenes", sa.Column("character_action", sa.Text(), nullable=False, server_default=""))
    op.add_column("scenes", sa.Column("facial_expression", sa.Text(), nullable=False, server_default=""))
    op.add_column("scenes", sa.Column("speaker_visible", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("scenes", sa.Column("lip_sync_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.drop_constraint("generation_jobs_status_check", "generation_jobs", type_="check")
    op.create_check_constraint(
        "generation_jobs_status_check", "generation_jobs",
        "status IN ('DRAFT','VALIDATING','QUEUED','SCRIPT_GENERATING','AWAITING_STORYBOARD_APPROVAL',"
        "'REFERENCE_GENERATING','SCENE_GENERATING','VOICE_GENERATING','LIP_SYNC_GENERATING',"
        "'AWAITING_LIP_SYNC_REVIEW','ASSET_VALIDATING','COMPOSING','FINAL_VALIDATING','COMPLETED',"
        "'PAUSED_QUOTA','AWAITING_USER_APPROVAL','FAILED','CANCELLED')",
    )


def downgrade() -> None:
    op.drop_constraint("generation_jobs_status_check", "generation_jobs", type_="check")
    op.create_check_constraint(
        "generation_jobs_status_check", "generation_jobs",
        "status IN ('DRAFT','VALIDATING','QUEUED','SCRIPT_GENERATING','AWAITING_STORYBOARD_APPROVAL',"
        "'REFERENCE_GENERATING','SCENE_GENERATING','VOICE_GENERATING','LIP_SYNC_GENERATING',"
        "'ASSET_VALIDATING','COMPOSING','FINAL_VALIDATING','COMPLETED','PAUSED_QUOTA',"
        "'AWAITING_USER_APPROVAL','FAILED','CANCELLED')",
    )
    for name in ("lip_sync_required", "speaker_visible", "facial_expression", "character_action",
                 "character_id", "camera_framing"):
        op.drop_column("scenes", name)
