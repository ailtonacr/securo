"""Scheduled financial agents and execution history.

Revision ID: 150
Revises: 149
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "150"
down_revision = "149"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_automations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", UUID(as_uuid=True), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("frequency", sa.String(16), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("hour", sa.Integer(), nullable=False),
        sa.Column("minute", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(80), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("email", sa.Boolean(), nullable=False),
        sa.Column("detailed_email", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_cursor", sa.DateTime(timezone=True), nullable=True),
    )
    for column in ("workspace_id", "user_id", "agent_id", "next_run_at"):
        op.create_index(f"ix_agent_automations_{column}", "agent_automations", [column])
    op.create_table(
        "agent_automation_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("automation_id", UUID(as_uuid=True), sa.ForeignKey("agent_automations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slot", sa.String(90), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("conversation_id", UUID(as_uuid=True), sa.ForeignKey("agent_conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("error", sa.String(64), nullable=True),
        sa.Column("email_status", sa.String(16), nullable=False),
        sa.UniqueConstraint("automation_id", "slot", name="uq_automation_run_slot"),
    )
    for column in ("workspace_id", "user_id", "automation_id"):
        op.create_index(f"ix_agent_automation_runs_{column}", "agent_automation_runs", [column])
    op.create_index("ix_automation_runs_status", "agent_automation_runs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_table("agent_automation_runs")
    op.drop_table("agent_automations")
