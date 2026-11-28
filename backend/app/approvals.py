"""Shared helpers for approval workflows and their history."""
from .models import ApprovalEvent, User


def record(db, entity_type, entity_id, action, actor, level=None, comment=None):
    db.add(ApprovalEvent(entity_type=entity_type, entity_id=entity_id, action=action, level=level,
                         actor_id=actor.id, comment=(comment or None) and comment[:500]))


def history(db, entity_type, entity_id):
    rows = (db.query(ApprovalEvent).filter_by(entity_type=entity_type, entity_id=entity_id)
            .order_by(ApprovalEvent.id).all())
    names = {u.id: u.username for u in db.query(User).filter(User.id.in_({r.actor_id for r in rows}))} if rows else {}
    return [{"id": r.id, "action": r.action, "level": r.level, "actor": names.get(r.actor_id), "actor_id": r.actor_id,
             "comment": r.comment, "at": r.created_at.isoformat()} for r in rows]


def approvers_so_far(db, entity_type, entity_id) -> set[int]:
    return {r.actor_id for r in db.query(ApprovalEvent).filter_by(entity_type=entity_type, entity_id=entity_id,
                                                                    action="APPROVED")}
