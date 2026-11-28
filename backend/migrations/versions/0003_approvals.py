"""module 2: approval history, settings, salary-change approval and multi-level payroll approval

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

from app.migration_utils import grant_permissions

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=30), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_approval_events_entity", "approval_events", ["entity_type", "entity_id"])
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("employee_salary_rates") as b:
        # existing rates were effective immediately under the old rules -> ACTIVE
        b.add_column(sa.Column("status", sa.String(length=10), server_default="ACTIVE", nullable=False))
        b.add_column(sa.Column("approved_by", sa.Integer(), nullable=True))
        b.add_column(sa.Column("approved_at", sa.DateTime(), nullable=True))
        b.create_foreign_key("fk_salary_rates_approved_by", "users", ["approved_by"], ["id"])
    with op.batch_alter_table("payment_runs") as b:
        b.add_column(sa.Column("approvals_done", sa.Integer(), server_default="0", nullable=False))
        b.add_column(sa.Column("approvals_required", sa.Integer(), server_default="1", nullable=False))
    # runs approved under the old single-level rule count as one approval
    op.execute("UPDATE payment_runs SET approvals_done = 1 WHERE status IN ('APPROVED', 'PROCESSED')")
    grant_permissions(op, {"ADMIN": ["settings:read", "settings:update"],
                           "FINANCE_OFFICER": ["salary_rate:approve", "approval:read"]})


def downgrade() -> None:
    with op.batch_alter_table("payment_runs") as b:
        b.drop_column("approvals_required")
        b.drop_column("approvals_done")
    with op.batch_alter_table("employee_salary_rates") as b:
        b.drop_constraint("fk_salary_rates_approved_by", type_="foreignkey")
        b.drop_column("approved_at")
        b.drop_column("approved_by")
        b.drop_column("status")
    op.drop_table("system_settings")
    op.drop_index("ix_approval_events_entity", table_name="approval_events")
    op.drop_table("approval_events")
