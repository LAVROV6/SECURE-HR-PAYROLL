"""module 8: EMPLOYEE role for the self-service portal

Revision ID: 0010
Revises: 0009
"""
from alembic import op

from app.migration_utils import ensure_role, grant_permissions

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ensure_role(op, "EMPLOYEE")
    grant_permissions(op, {"EMPLOYEE": ["self:read", "self:leave", "self:clock"]})


def downgrade() -> None:
    pass  # the role and its permission rows are harmless; removing them could orphan accounts
