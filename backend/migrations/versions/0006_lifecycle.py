"""HR lifecycle: employment history, onboarding/offboarding tasks, user -> employee link

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employment_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=30), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_employment_events_employee", "employment_events", ["employee_id", "effective_date"])
    op.create_table(
        "lifecycle_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("process", sa.String(length=12), nullable=False),
        sa.Column("title", sa.String(length=150), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("done_at", sa.DateTime(), nullable=True),
        sa.Column("done_by", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(["done_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_lifecycle_tasks_employee", "lifecycle_tasks", ["employee_id", "process"])
    # existing employees get a HIRED event so their history is not empty
    op.execute("INSERT INTO employment_events (employee_id, event_type, effective_date, created_by, created_at) "
               "SELECT id, 'HIRED', COALESCE(hire_date, DATE(created_at), CURRENT_DATE), created_by, "
               "COALESCE(created_at, CURRENT_TIMESTAMP) FROM employees")
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("employee_id", sa.Integer(), nullable=True))
        b.create_unique_constraint("uq_users_employee_id", ["employee_id"])
        b.create_foreign_key("fk_users_employee_id", "employees", ["employee_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.drop_constraint("fk_users_employee_id", type_="foreignkey")
        b.drop_constraint("uq_users_employee_id", type_="unique")
        b.drop_column("employee_id")
    op.drop_index("ix_lifecycle_tasks_employee", table_name="lifecycle_tasks")
    op.drop_table("lifecycle_tasks")
    op.drop_index("ix_employment_events_employee", table_name="employment_events")
    op.drop_table("employment_events")
