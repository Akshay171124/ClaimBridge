"""Reconcile submitted claims (837P) against payer remittances (835).

Matching key: 837 CLM01 == 835 CLP01 (the provider's patient control number,
which payers are required to echo back). Each claim ends in exactly one
status, plus any number of discrepancies that need a human look.

Status precedence:
  REVERSED                 CLP02 = 22
  DENIED                   CLP02 = 4, or nothing paid and denial adjustments present
  PATIENT_RESPONSIBILITY   nothing paid, balance moved entirely to the patient
  PARTIAL_DENIAL           something paid, but some lines or amounts denied
  PAID                     paid, remaining balance is contractual or patient share
  AWAITING_REMITTANCE      claim submitted, no remittance yet
  UNMATCHED_REMITTANCE     remittance for a claim we never submitted
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum

from ..models import Claim, RemitClaim, Remittance
from .carc import describe, is_denial

ZERO = Decimal("0")


class ReconStatus(str, Enum):
    PAID = "PAID"
    PARTIAL_DENIAL = "PARTIAL_DENIAL"
    DENIED = "DENIED"
    PATIENT_RESPONSIBILITY = "PATIENT_RESPONSIBILITY"
    REVERSED = "REVERSED"
    AWAITING_REMITTANCE = "AWAITING_REMITTANCE"
    UNMATCHED_REMITTANCE = "UNMATCHED_REMITTANCE"


@dataclass
class ReconResult:
    patient_control_number: str
    status: ReconStatus
    payer: str
    billed: Decimal = ZERO
    paid: Decimal = ZERO
    patient_responsibility: Decimal = ZERO
    contractual: Decimal = ZERO
    denied: Decimal = ZERO
    denial_codes: list[str] = field(default_factory=list)
    denied_procedures: list[str] = field(default_factory=list)
    remark_codes: list[str] = field(default_factory=list)
    discrepancies: list[str] = field(default_factory=list)
    days_outstanding: int | None = None
    claim: Claim | None = None
    remit: RemitClaim | None = None

    @property
    def needs_work(self) -> bool:
        return self.status in {
            ReconStatus.DENIED,
            ReconStatus.PARTIAL_DENIAL,
            ReconStatus.AWAITING_REMITTANCE,
            ReconStatus.UNMATCHED_REMITTANCE,
            ReconStatus.REVERSED,
        } or bool(self.discrepancies)


def reconcile(
    claims: list[Claim], remittances: list[Remittance], as_of: date
) -> list[ReconResult]:
    remits: dict[str, tuple[RemitClaim, Remittance]] = {}
    results: list[ReconResult] = []
    for remittance in remittances:
        for remit in remittance.claims:
            pcn = remit.patient_control_number
            if pcn in remits:
                # Keep the latest; flag that the payer sent more than one adjudication.
                remit.issues.append(f"Multiple remittances received for {pcn}")
            remits[pcn] = (remit, remittance)

    submitted = {c.patient_control_number for c in claims}
    for claim in claims:
        pair = remits.get(claim.patient_control_number)
        if pair is None:
            service_date = claim.first_service_date
            results.append(
                ReconResult(
                    patient_control_number=claim.patient_control_number,
                    status=ReconStatus.AWAITING_REMITTANCE,
                    payer=claim.payer.name,
                    billed=claim.total_charge,
                    days_outstanding=(as_of - service_date).days if service_date else None,
                    discrepancies=list(claim.issues),
                    claim=claim,
                )
            )
        else:
            results.append(_match(claim, *pair))

    for pcn, (remit, remittance) in remits.items():
        if pcn not in submitted:
            results.append(
                ReconResult(
                    patient_control_number=pcn,
                    status=ReconStatus.UNMATCHED_REMITTANCE,
                    payer=remittance.payer.name,
                    billed=remit.total_charge,
                    paid=remit.paid,
                    discrepancies=["Remittance does not match any submitted claim", *remit.issues],
                    remit=remit,
                )
            )
    return results


def _match(claim: Claim, remit: RemitClaim, remittance: Remittance) -> ReconResult:
    result = ReconResult(
        patient_control_number=claim.patient_control_number,
        status=ReconStatus.PAID,
        payer=remittance.payer.name or claim.payer.name,
        billed=claim.total_charge,
        paid=remit.paid,
        claim=claim,
        remit=remit,
        remark_codes=remit.remark_codes(),
        discrepancies=[*claim.issues, *remit.issues, *remittance.issues],
    )

    for adj in remit.all_adjustments():
        category = describe(adj.reason).category
        if adj.group == "PR":
            result.patient_responsibility += adj.amount
        elif category == "contractual":
            result.contractual += adj.amount
        if is_denial(adj.group, adj.reason):
            result.denied += adj.amount
            if adj.code not in result.denial_codes:
                result.denial_codes.append(adj.code)

    for line in remit.lines:
        if any(is_denial(a.group, a.reason) for a in line.adjustments):
            result.denied_procedures.append(line.procedure_code)

    if remit.total_charge != claim.total_charge:
        result.discrepancies.append(
            f"Payer charge {remit.total_charge} differs from billed {claim.total_charge}"
        )
    if remit.lines:
        remitted = {(ln.procedure_code, ln.service_date) for ln in remit.lines}
        for line in claim.lines:
            if (line.procedure_code, line.service_date) not in remitted:
                result.discrepancies.append(
                    f"Billed line {line.procedure_code} on {line.service_date} missing from remittance"
                )

    if remit.status_code == "22":
        result.status = ReconStatus.REVERSED
    elif remit.status_code == "4" or (remit.paid == ZERO and result.denied > ZERO):
        result.status = ReconStatus.DENIED
        if result.denied == ZERO:
            result.denied = claim.total_charge
    elif remit.paid == ZERO and result.patient_responsibility > ZERO:
        result.status = ReconStatus.PATIENT_RESPONSIBILITY
    elif result.denied > ZERO:
        result.status = ReconStatus.PARTIAL_DENIAL
    return result
