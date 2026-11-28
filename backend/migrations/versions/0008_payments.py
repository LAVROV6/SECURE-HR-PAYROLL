"""module 6: payments (references, status, reconciliation) + backfill for processed runs

Revision ID: 0008
Revises: 0007
"""
from datetime import datetime

import sqlalchemy as sa
from alembic import op

from app.migration_utils import grant_permissions

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    payments = op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("reference", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("bank_reference", sa.String(length=60), nullable=True),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.Column("failure_reason", sa.String(length=200), nullable=True),
        sa.Column("reconciled_at", sa.DateTime(), nullable=True),
        sa.Column("reconciled_by", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"]),
        sa.ForeignKeyConstraint(["reconciled_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["record_id"], ["payroll_records.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["payment_runs.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id"),
        sa.UniqueConstraint("reference"),
    )
    op.create_index("ix_payments_run_status", "payments", ["run_id", "status"])
    # runs that were already PROCESSED get PENDING payments (to be confirmed or reconciled by Finance)
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT r.id, r.employee_id, p.id, p.period_label FROM payroll_records r "
        "JOIN payment_runs p ON p.id = r.run_id WHERE p.status = 'PROCESSED'")).all()
    if rows:
        op.bulk_insert(payments, [{"run_id": run_id, "record_id": rid, "employee_id": emp,
                                   "reference": f"PAY-{period}-R{run_id:04d}-E{emp:05d}", "status": "PENDING",
                                   "created_at": datetime.utcnow()} for rid, emp, run_id, period in rows])
    grant_permissions(op, {"FINANCE_OFFICER": ["payment:read", "payment:manage"]})


def downgrade() -> None:
    op.drop_index("ix_payments_run_status", table_name="payments")
    op.drop_table("payments")
