"""Tamper-evident audit log (HIPAA Security Rule audit controls, 164.312(b)).

Each entry stores the SHA-256 hash of the previous entry, so editing,
deleting or reordering any past entry breaks verification for everything
after it. Entries record who did what to which resource and whether it was
allowed. They never record PHI values: resources are referenced by
pseudonymous keys, and details are checked against a deny-list of PHI field
names before they are written.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64
PHI_FIELD_NAMES = {
    "name", "first_name", "last_name", "birth_date", "dob", "member_id", "mrn",
    "address", "phone", "ssn", "patient_control_number",
}


class AuditIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuditEntry:
    seq: int
    timestamp: str
    actor: str
    role: str
    action: str
    resource: str
    outcome: str
    detail: dict
    prev_hash: str
    hash: str

    def as_dict(self) -> dict:
        return {
            "seq": self.seq,
            "timestamp": self.timestamp,
            "actor": self.actor,
            "role": self.role,
            "action": self.action,
            "resource": self.resource,
            "outcome": self.outcome,
            "detail": self.detail,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }


def _digest(body: dict, prev_hash: str) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: str | Path | None = None):
        self._entries: list[AuditEntry] = []
        self._path = Path(path) if path else None

    @property
    def entries(self) -> list[AuditEntry]:
        return list(self._entries)

    def record(
        self,
        actor: str,
        role: str,
        action: str,
        resource: str,
        outcome: str = "allowed",
        detail: dict | None = None,
    ) -> AuditEntry:
        detail = detail or {}
        leaked = PHI_FIELD_NAMES.intersection(k.lower() for k in detail)
        if leaked:
            raise ValueError(f"Audit detail must not contain PHI fields: {sorted(leaked)}")
        prev_hash = self._entries[-1].hash if self._entries else GENESIS
        body = {
            "seq": len(self._entries) + 1,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "role": role,
            "action": action,
            "resource": resource,
            "outcome": outcome,
            "detail": detail,
        }
        entry = AuditEntry(**body, prev_hash=prev_hash, hash=_digest(body, prev_hash))
        self._entries.append(entry)
        if self._path:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.as_dict(), sort_keys=True) + "\n")
        return entry

    def verify(self) -> None:
        verify_entries([e.as_dict() for e in self._entries])

    @staticmethod
    def verify_file(path: str | Path) -> None:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        verify_entries([json.loads(line) for line in lines if line.strip()])


def verify_entries(entries: list[dict]) -> None:
    prev_hash = GENESIS
    for expected_seq, entry in enumerate(entries, start=1):
        if entry["seq"] != expected_seq:
            raise AuditIntegrityError(f"Sequence gap at entry {expected_seq}")
        if entry["prev_hash"] != prev_hash:
            raise AuditIntegrityError(f"Chain broken at entry {expected_seq}")
        body = {k: entry[k] for k in ("seq", "timestamp", "actor", "role", "action", "resource", "outcome", "detail")}
        if _digest(body, prev_hash) != entry["hash"]:
            raise AuditIntegrityError(f"Entry {expected_seq} was modified")
        prev_hash = entry["hash"]
