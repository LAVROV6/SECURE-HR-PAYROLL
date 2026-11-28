"""module 5: department snapshot on payroll records (+ report:read)

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

from app.migration_utils import grant_permissions

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("payroll_records") as b:
        b.add_column(sa.Column("department_id", sa.Integer(), nullable=True))
        b.create_index("ix_payroll_records_department_id", ["department_id"])
        b.create_foreign_key("fk_payroll_records_department", "departments", ["department_id"], ["id"])
    # existing records: best available value is the employee's current department
    op.execute("UPDATE payroll_records SET department_id = "
               "(SELECT department_id FROM employees WHERE employees.id = payroll_records.employee_id)")
    grant_permissions(op, {"FINANCE_OFFICER": ["report:read"]})


def downgrade() -> None:
    with op.batch_alter_table("payroll_records") as b:
        b.drop_constraint("fk_payroll_records_department", type_="foreignkey")
        b.drop_index("ix_payroll_records_department_id")
        b.drop_column("department_id")
