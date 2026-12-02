"""Personal Pluggy credentials and connection identity binding.

Revision ID: 149
Revises: 148
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "149"
down_revision = "148"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_pluggy_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("client_id_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("client_id_encrypted", sa.Text(), nullable=False),
        sa.Column("client_secret_encrypted", sa.Text(), nullable=False),
    )
    op.add_column("bank_connections", sa.Column("pluggy_credential_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("bank_connections", "pluggy_credential_digest")
    op.drop_table("user_pluggy_credentials")
