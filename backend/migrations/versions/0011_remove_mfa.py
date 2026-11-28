"""remove two-factor authentication (TOTP): recovery codes table, users.totp_* columns, user:reset_mfa

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    pid = conn.execute(sa.text("select id from permissions where code='user:reset_mfa'")).scalar()
    if pid is not None:
        conn.execute(sa.text("delete from role_permissions where permission_id=:p"), {"p": pid})
        conn.execute(sa.text("delete from permissions where id=:p"), {"p": pid})
    op.drop_table("mfa_recovery_codes")
    with op.batch_alter_table("users") as b:  # batch mode: SQLite cannot drop columns in place
        b.drop_column("totp_secret")
        b.drop_column("totp_enabled")
        b.drop_column("totp_last_step")


def downgrade() -> None:
    # Restores the schema only: secrets and recovery codes that were deleted cannot come back,
    # so every user would have to enrol 2FA again.
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("totp_secret", sa.LargeBinary(), nullable=True))
        b.add_column(sa.Column("totp_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("totp_last_step", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=255), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
