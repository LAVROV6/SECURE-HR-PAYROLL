"""module 1: payslip line-item snapshots + payslip:read permission

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

from app.migration_utils import grant_permissions

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payroll_record_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.LargeBinary(), nullable=False),
        sa.Column("hours", sa.LargeBinary(), nullable=True),
        sa.Column("hourly_rate", sa.LargeBinary(), nullable=True),
        sa.ForeignKeyConstraint(["record_id"], ["payroll_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_payroll_record_items_record_id", "payroll_record_items", ["record_id"])
    grant_permissions(op, {"FINANCE_OFFICER": ["payslip:read"]})


def downgrade() -> None:
    op.drop_index("ix_payroll_record_items_record_id", table_name="payroll_record_items")
    op.drop_table("payroll_record_items")
