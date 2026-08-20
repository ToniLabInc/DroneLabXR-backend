"""Initial DLXR schema

Revision ID: 20260319_0001
Revises:
Create Date: 2026-03-19 00:00:00
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260319_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lti_platforms",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("client_id", sa.String(length=256), nullable=False),
        sa.Column("deployment_id", sa.String(length=256), nullable=False, server_default="1"),
        sa.Column("auth_login_url", sa.String(length=1024), nullable=False),
        sa.Column("auth_token_url", sa.String(length=1024), nullable=False),
        sa.Column("keyset_url", sa.String(length=1024), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("issuer"),
    )

    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("learner_id", sa.String(length=256), nullable=False),
        sa.Column("mission_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("lti_lineitem_url", sa.String(length=1024), nullable=True),
        sa.Column("lti_access_token", sa.Text(), nullable=True),
        sa.Column("lti_launch_id", sa.String(length=256), nullable=True),
        sa.Column("lti_user_sub", sa.String(length=256), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sessions_learner_id", "sessions", ["learner_id"])
    op.create_index("ix_sessions_mission_id", "sessions", ["mission_id"])
    op.create_index("ix_sessions_lti_launch_id", "sessions", ["lti_launch_id"])

    op.create_table(
        "telemetry",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("pos_x", sa.Float(), nullable=True),
        sa.Column("pos_y", sa.Float(), nullable=True),
        sa.Column("pos_z", sa.Float(), nullable=True),
        sa.Column("rot_x", sa.Float(), nullable=True),
        sa.Column("rot_y", sa.Float(), nullable=True),
        sa.Column("rot_z", sa.Float(), nullable=True),
        sa.Column("rot_w", sa.Float(), nullable=True),
        sa.Column("frame_rate", sa.Float(), nullable=True),
        sa.Column("battery_level", sa.Float(), nullable=True),
        sa.Column("event_type", sa.String(length=128), nullable=True),
        sa.Column("event_data", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_telemetry_session_id", "telemetry", ["session_id"])

    op.create_table(
        "xapi_statements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stored_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("statement", sa.JSON(), nullable=False),
        sa.Column("actor_mbox", sa.String(length=256), nullable=True),
        sa.Column("verb_id", sa.String(length=512), nullable=True),
        sa.Column("object_id", sa.String(length=512), nullable=True),
        sa.Column("lrs_forwarded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("lrs_forwarded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lrs_last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lrs_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lrs_last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_xapi_statements_session_id", "xapi_statements", ["session_id"])
    op.create_index("ix_xapi_statements_actor_mbox", "xapi_statements", ["actor_mbox"])
    op.create_index("ix_xapi_statements_verb_id", "xapi_statements", ["verb_id"])
    op.create_index("ix_xapi_statements_lrs_forwarded", "xapi_statements", ["lrs_forwarded"])


def downgrade() -> None:
    op.drop_index("ix_xapi_statements_lrs_forwarded", table_name="xapi_statements")
    op.drop_index("ix_xapi_statements_verb_id", table_name="xapi_statements")
    op.drop_index("ix_xapi_statements_actor_mbox", table_name="xapi_statements")
    op.drop_index("ix_xapi_statements_session_id", table_name="xapi_statements")
    op.drop_table("xapi_statements")

    op.drop_index("ix_telemetry_session_id", table_name="telemetry")
    op.drop_table("telemetry")

    op.drop_index("ix_sessions_lti_launch_id", table_name="sessions")
    op.drop_index("ix_sessions_mission_id", table_name="sessions")
    op.drop_index("ix_sessions_learner_id", table_name="sessions")
    op.drop_table("sessions")

    op.drop_table("lti_platforms")
