"""Role-based access control (HIPAA Security Rule access control, 164.312(a)).

Permissions follow the minimum-necessary idea: the work queue is
de-identified, so roles that only manage the queue never need PHI access.
Every PHI access and every denial is written to the audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .audit import AuditLog


class Permission(str, Enum):
    INGEST = "ingest"
    READ_PHI = "read_phi"
    READ_WORKLIST = "read_worklist"
    UPDATE_WORKITEM = "update_workitem"
    READ_AUDIT = "read_audit"


ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "admin": frozenset(Permission),
    "integration": frozenset({Permission.INGEST}),
    "biller": frozenset({Permission.READ_PHI, Permission.READ_WORKLIST, Permission.UPDATE_WORKITEM}),
    "auditor": frozenset({Permission.READ_AUDIT, Permission.READ_WORKLIST}),
    "viewer": frozenset({Permission.READ_WORKLIST}),
}

_ALWAYS_AUDITED = {Permission.READ_PHI, Permission.READ_AUDIT, Permission.INGEST}


class AccessDenied(PermissionError):
    pass


@dataclass(frozen=True)
class User:
    id: str
    role: str

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, frozenset())


def authorize(user: User, permission: Permission, audit: AuditLog, resource: str) -> None:
    allowed = user.can(permission)
    if not allowed or permission in _ALWAYS_AUDITED:
        audit.record(
            actor=user.id,
            role=user.role,
            action=permission.value,
            resource=resource,
            outcome="allowed" if allowed else "denied",
        )
    if not allowed:
        raise AccessDenied(f"Role '{user.role}' lacks permission '{permission.value}'")
