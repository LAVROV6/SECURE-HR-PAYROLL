"""Helpers used by Alembic data migrations."""
import sqlalchemy as sa


def grant_permissions(op, grants: dict[str, list[str]]):
    """Adds new permission codes and gives them to the named default roles, if those roles exist.
    Existing assignments (including an admin's later edits) are never removed. Idempotent."""
    conn = op.get_bind()
    for role_name, codes in grants.items():
        role_id = conn.execute(sa.text("select id from roles where name=:n"), {"n": role_name}).scalar()
        for code in codes:
            pid = conn.execute(sa.text("select id from permissions where code=:c"), {"c": code}).scalar()
            if pid is None:
                conn.execute(sa.text("insert into permissions (code) values (:c)"), {"c": code})
                pid = conn.execute(sa.text("select id from permissions where code=:c"), {"c": code}).scalar()
            if role_id is None:
                continue
            exists = conn.execute(sa.text("select 1 from role_permissions where role_id=:r and permission_id=:p"),
                                  {"r": role_id, "p": pid}).scalar()
            if not exists:
                conn.execute(sa.text("insert into role_permissions (role_id, permission_id) values (:r, :p)"),
                             {"r": role_id, "p": pid})


def ensure_role(op, name: str):
    """Adds a role to an EXISTING deployment. On a fresh database (no roles yet) it does nothing:
    `python -m app.seed` then creates all roles in their normal order."""
    conn = op.get_bind()
    if conn.execute(sa.text("select count(*) from roles")).scalar() == 0:
        return
    if conn.execute(sa.text("select id from roles where name=:n"), {"n": name}).scalar() is None:
        conn.execute(sa.text("insert into roles (name) values (:n)"), {"n": name})
