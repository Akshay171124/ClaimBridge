"""Denial and follow-up work queue.

Items are de-identified: they reference claims by a pseudonymous key and hold
only payer, codes, procedure codes and amounts, so the queue can be shown to
roles without PHI access. A biller resolves the key back to the claim through
an audited PHI read.

Lifecycle (invalid transitions are rejected):
  OPEN -> IN_PROGRESS -> APPEALED | RESUBMITTED | RESOLVED | WRITTEN_OFF
  APPEALED / RESUBMITTED can return to IN_PROGRESS or close as RESOLVED.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from ..recon.carc import CATEGORY_ACTIONS, describe
from ..recon.engine import ReconResult, ReconStatus
from ..security.audit import AuditLog
from ..security.crypto import Pseudonymizer
from ..security.rbac import Permission, User, authorize


class ItemStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    APPEALED = "APPEALED"
    RESUBMITTED = "RESUBMITTED"
    RESOLVED = "RESOLVED"
    WRITTEN_OFF = "WRITTEN_OFF"


TRANSITIONS: dict[ItemStatus, set[ItemStatus]] = {
    ItemStatus.OPEN: {ItemStatus.IN_PROGRESS, ItemStatus.WRITTEN_OFF},
    ItemStatus.IN_PROGRESS: {
        ItemStatus.OPEN, ItemStatus.APPEALED, ItemStatus.RESUBMITTED,
        ItemStatus.RESOLVED, ItemStatus.WRITTEN_OFF,
    },
    ItemStatus.APPEALED: {ItemStatus.IN_PROGRESS, ItemStatus.RESOLVED, ItemStatus.WRITTEN_OFF},
    ItemStatus.RESUBMITTED: {ItemStatus.IN_PROGRESS, ItemStatus.RESOLVED},
    ItemStatus.RESOLVED: set(),
    ItemStatus.WRITTEN_OFF: set(),
}


class InvalidTransition(ValueError):
    pass


@dataclass
class WorkItem:
    id: str
    claim_key: str
    kind: str
    payer: str
    amount_at_risk: Decimal
    codes: list[str]
    remark_codes: list[str]
    procedure_codes: list[str]
    category: str
    recommended_action: str
    priority: str
    days_outstanding: int | None
    status: ItemStatus = ItemStatus.OPEN
    assignee: str | None = None
    history: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "claim_key": self.claim_key,
            "kind": self.kind,
            "payer": self.payer,
            "amount_at_risk": str(self.amount_at_risk),
            "codes": self.codes,
            "remark_codes": self.remark_codes,
            "procedure_codes": self.procedure_codes,
            "category": self.category,
            "recommended_action": self.recommended_action,
            "priority": self.priority,
            "days_outstanding": self.days_outstanding,
            "status": self.status.value,
            "assignee": self.assignee,
            "history": self.history,
        }


def _priority(amount: Decimal, days: int | None, timely_filing_days: int) -> str:
    if days is not None and days >= timely_filing_days - 15:
        return "HIGH"  # close to the filing deadline, money is about to be lost for good
    if amount >= Decimal("250"):
        return "HIGH"
    if amount >= Decimal("75"):
        return "MEDIUM"
    return "LOW"


_PRIORITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


class WorkQueue:
    def __init__(
        self,
        audit: AuditLog,
        pseudonymizer: Pseudonymizer,
        timely_filing_days: int = 90,
        follow_up_after_days: int = 30,
    ):
        self._audit = audit
        self._pseudo = pseudonymizer
        self._timely = timely_filing_days
        self._follow_up = follow_up_after_days
        self._items: dict[str, WorkItem] = {}

    def build(self, user: User, results: list[ReconResult]) -> list[WorkItem]:
        authorize(user, Permission.INGEST, self._audit, "worklist")
        created = []
        for result in results:
            if not result.needs_work or self._not_yet_due(result):
                continue
            item = self._item_for(result)
            self._items[item.id] = item
            created.append(item)
        self._audit.record(user.id, user.role, "worklist.build", "worklist", detail={"items": len(created)})
        return created

    def _not_yet_due(self, r: ReconResult) -> bool:
        """Unpaid claims inside the normal payment window don't need a person yet."""
        return (
            r.status == ReconStatus.AWAITING_REMITTANCE
            and not r.discrepancies
            and r.days_outstanding is not None
            and r.days_outstanding < self._follow_up
        )

    def _item_for(self, r: ReconResult) -> WorkItem:
        claim_key = self._pseudo.key_for("clm", r.patient_control_number)
        if r.status in (ReconStatus.DENIED, ReconStatus.PARTIAL_DENIAL) and r.denial_codes:
            # Route by the denial carrying the most money.
            adjustments = [a for a in r.remit.all_adjustments() if a.code in r.denial_codes]
            top = max(adjustments, key=lambda a: a.amount)
            info = describe(top.reason)
            category, action, amount = info.category, info.action, r.denied
            kind = r.status.value
        elif r.status == ReconStatus.DENIED:
            # Denied (CLP02 = 4) without a usable CAS reason: route to manual review.
            category, amount, kind = "other", r.denied, r.status.value
            action = CATEGORY_ACTIONS["other"]
        elif r.status == ReconStatus.AWAITING_REMITTANCE:
            category, amount, kind = "follow_up", r.billed, r.status.value
            action = "Check claim status (276/277); resubmit if the payer has no record of it."
        elif r.status == ReconStatus.UNMATCHED_REMITTANCE:
            category, amount, kind = "posting", r.paid, r.status.value
            action = "Identify the claim this payment belongs to before posting it."
        elif r.status == ReconStatus.REVERSED:
            category, amount, kind = "posting", r.billed, r.status.value
            action = "Review the payment reversal and the corrected claim that should follow."
        else:
            category, amount, kind = "data_quality", r.billed, "DISCREPANCY"
            action = CATEGORY_ACTIONS["other"]
        return WorkItem(
            id=str(uuid.uuid4()),
            claim_key=claim_key,
            kind=kind,
            payer=r.payer,
            amount_at_risk=amount,
            codes=list(r.denial_codes),
            remark_codes=list(r.remark_codes),
            procedure_codes=list(r.denied_procedures),
            category=category,
            recommended_action=action,
            priority=_priority(amount, r.days_outstanding, self._timely),
            days_outstanding=r.days_outstanding,
        )

    def list(self, user: User, status: ItemStatus | None = None) -> list[WorkItem]:
        authorize(user, Permission.READ_WORKLIST, self._audit, "worklist")
        items = [i for i in self._items.values() if status is None or i.status == status]
        return sorted(items, key=lambda i: (_PRIORITY_ORDER[i.priority], -i.amount_at_risk))

    def get(self, item_id: str) -> WorkItem:
        try:
            return self._items[item_id]
        except KeyError:
            raise KeyError(f"No work item {item_id}") from None

    def assign(self, user: User, item_id: str, assignee: str) -> WorkItem:
        authorize(user, Permission.UPDATE_WORKITEM, self._audit, f"workitem:{item_id}")
        item = self.get(item_id)
        item.assignee = assignee
        self._log(user, item, "assign", {"assignee": assignee})
        return item

    def transition(self, user: User, item_id: str, new_status: ItemStatus, note: str = "") -> WorkItem:
        authorize(user, Permission.UPDATE_WORKITEM, self._audit, f"workitem:{item_id}")
        item = self.get(item_id)
        if new_status not in TRANSITIONS[item.status]:
            self._audit.record(
                user.id, user.role, "workitem.transition", f"workitem:{item_id}", outcome="rejected",
                detail={"from": item.status.value, "to": new_status.value},
            )
            raise InvalidTransition(f"Cannot move {item.status.value} to {new_status.value}")
        previous = item.status
        item.status = new_status
        self._log(user, item, "transition", {"from": previous.value, "to": new_status.value}, note)
        return item

    def _log(self, user: User, item: WorkItem, action: str, detail: dict, note: str = "") -> None:
        stamp = datetime.now(timezone.utc).isoformat()
        entry = {"at": stamp, "by": user.id, "action": action, **detail}
        if note:
            entry["note"] = note
        item.history.append(entry)
        # Free-text notes can contain PHI, so the audit log records only that one exists.
        self._audit.record(
            user.id, user.role, f"workitem.{action}", f"workitem:{item.id}",
            detail={**detail, "has_note": bool(note)},
        )
