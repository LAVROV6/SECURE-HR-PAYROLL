from fastapi import Request

from .models import AuditLog


def client_ip(request: Request | None):
    if request is None or request.client is None:
        return None
    return request.client.host


def audit(db, action, result, user=None, request=None, resource_type=None, resource_id=None,
          details=None, username_attempted=None, failure_reason=None, signed=False):
    """Add an audit row to the current transaction. Caller commits.
    `details` must hold field NAMES / ids only, never passwords, tokens or amounts."""
    row = AuditLog(
        user_id=user.id if user else None,
        username_attempted=username_attempted,
        role_at_time=user.role.name if user else None,
        action=action, result=result, failure_reason=failure_reason,
        resource_type=resource_type, resource_id=str(resource_id) if resource_id is not None else None,
        source_ip=client_ip(request), details=details,
    )
    if signed and request is not None:
        row.signature_key_id = request.headers.get("x-key-id")
        row.request_signature = request.headers.get("x-signature")
    db.add(row)
    return row
