"""X12 835 (005010X221A1) remittance advice parser.

Structure used here:
  BPR      payment amount (BPR02) and date (BPR16)
  TRN      check or EFT trace number (TRN02)
  N1*PR    payer, N1*PE payee
  2100 CLP claim payment: CLP01 patient control number (echoes 837 CLM01),
           CLP02 status, CLP03 charge, CLP04 paid, CLP05 patient responsibility
  2110 SVC service line payment: SVC01 procedure, SVC02 charge, SVC03 paid
  CAS      adjustments: group code, then up to six reason/amount/quantity triplets
  LQ*HE    remittance advice remark codes (RARC)
  PLB      provider-level adjustments

Balancing rules checked after parsing (these are what payers' own
implementations must satisfy, so a failure means the file is wrong or the
parser is):
  service line:  SVC02 - SVC03 == sum(line CAS amounts)
  claim:         CLP03 - CLP04 == sum(claim CAS) + sum(all line CAS)
  remittance:    BPR02 == sum(CLP04) - sum(PLB amounts)
"""

from __future__ import annotations

from decimal import Decimal

from ..models import (
    Adjustment,
    Organization,
    Person,
    ProviderAdjustment,
    RemitClaim,
    RemitLine,
    Remittance,
)
from .tokenizer import Segment, Transaction, X12Error, to_date, to_decimal

CLAIM_STATUS = {
    "1": "Processed as primary",
    "2": "Processed as secondary",
    "3": "Processed as tertiary",
    "4": "Denied",
    "19": "Processed as primary, forwarded to additional payer",
    "20": "Processed as secondary, forwarded to additional payer",
    "21": "Processed as tertiary, forwarded to additional payer",
    "22": "Reversal of previous payment",
    "23": "Not our claim, forwarded to additional payer",
    "25": "Predetermination pricing only, no payment",
}

ZERO = Decimal("0")


def parse_835(transaction: Transaction) -> Remittance:
    if transaction.set_id != "835":
        raise X12Error(f"Expected an 835 transaction, got {transaction.set_id}")

    remittance = Remittance(
        payer=Organization(name=""),
        payee=Organization(name=""),
        payment_amount=ZERO,
        payment_date=None,
        trace_number="",
    )
    claim: RemitClaim | None = None
    line: RemitLine | None = None

    for seg in transaction.segments:
        tag = seg.tag
        if tag == "BPR":
            remittance.payment_amount = to_decimal(seg.get(2), "BPR02")
            remittance.payment_date = to_date(seg.get(16))
        elif tag == "TRN":
            remittance.trace_number = seg.get(2)
        elif tag == "N1" and seg.get(1) == "PR":
            remittance.payer = Organization(name=seg.get(2), identifier=seg.get(4))
        elif tag == "N1" and seg.get(1) == "PE":
            remittance.payee = Organization(name=seg.get(2), identifier=seg.get(4))
        elif tag == "CLP":
            claim = RemitClaim(
                patient_control_number=seg.get(1),
                status_code=seg.get(2),
                total_charge=to_decimal(seg.get(3), "CLP03"),
                paid=to_decimal(seg.get(4), "CLP04"),
                patient_responsibility=to_decimal(seg.get(5), "CLP05"),
                payer_claim_control_number=seg.get(7),
            )
            remittance.claims.append(claim)
            line = None
        elif tag == "PLB":
            remittance.provider_adjustments.extend(_parse_plb(seg))
            claim, line = None, None
        elif claim is None:
            continue
        elif tag == "NM1" and seg.get(1) == "QC":
            claim.patient = Person(
                last_name=seg.get(3), first_name=seg.get(4), member_id=seg.get(9)
            )
        elif tag == "DTM" and seg.get(1) == "232" and line is None:
            claim.statement_start = to_date(seg.get(2))
        elif tag == "SVC":
            procedure = seg.components(1)
            line = RemitLine(
                procedure_code=procedure[1] if len(procedure) > 1 else "",
                modifiers=[m for m in procedure[2:] if m],
                charge=to_decimal(seg.get(2), "SVC02"),
                paid=to_decimal(seg.get(3), "SVC03"),
                units=to_decimal(seg.get(5) or "1", "SVC05"),
            )
            claim.lines.append(line)
        elif tag == "DTM" and seg.get(1) == "472" and line is not None:
            line.service_date = to_date(seg.get(2))
        elif tag == "CAS":
            adjustments = parse_cas(seg)
            (line.adjustments if line is not None else claim.adjustments).extend(adjustments)
        elif tag == "LQ" and seg.get(1) == "HE" and line is not None:
            line.remark_codes.append(seg.get(2))

    _balance(remittance)
    return remittance


def parse_cas(seg: Segment) -> list[Adjustment]:
    """CAS01 is the group code; reason/amount/quantity triplets start at CAS02."""
    group = seg.get(1)
    adjustments = []
    for start in range(2, 20, 3):
        reason = seg.get(start)
        if not reason:
            continue
        quantity = seg.get(start + 2)
        adjustments.append(
            Adjustment(
                group=group,
                reason=reason,
                amount=to_decimal(seg.get(start + 1), "CAS amount"),
                quantity=to_decimal(quantity, "CAS quantity") if quantity else None,
            )
        )
    return adjustments


def _parse_plb(seg: Segment) -> list[ProviderAdjustment]:
    """PLB03/04, PLB05/06 ... are reason:reference composite and amount pairs."""
    result = []
    for start in range(3, 15, 2):
        parts = seg.components(start)
        if not parts:
            continue
        result.append(
            ProviderAdjustment(
                reason=parts[0],
                reference=parts[1] if len(parts) > 1 else "",
                amount=to_decimal(seg.get(start + 1), "PLB amount"),
            )
        )
    return result


def _balance(remittance: Remittance) -> None:
    for claim in remittance.claims:
        for line in claim.lines:
            line_adjusted = sum((a.amount for a in line.adjustments), start=ZERO)
            if line.charge - line.paid != line_adjusted:
                claim.issues.append(
                    f"Line {line.procedure_code}: charge {line.charge} - paid {line.paid} "
                    f"!= adjustments {line_adjusted}"
                )
        claim_adjusted = sum((a.amount for a in claim.all_adjustments()), start=ZERO)
        if claim.total_charge - claim.paid != claim_adjusted:
            claim.issues.append(
                f"Claim does not balance: charge {claim.total_charge} - paid {claim.paid} "
                f"!= adjustments {claim_adjusted}"
            )
        pr_total = sum(
            (a.amount for a in claim.all_adjustments() if a.group == "PR"), start=ZERO
        )
        if claim.lines and pr_total != claim.patient_responsibility:
            claim.issues.append(
                f"CLP05 patient responsibility {claim.patient_responsibility} "
                f"!= PR adjustments {pr_total}"
            )

    paid_total = sum((c.paid for c in remittance.claims), start=ZERO)
    plb_total = sum((p.amount for p in remittance.provider_adjustments), start=ZERO)
    if remittance.payment_amount != paid_total - plb_total:
        remittance.issues.append(
            f"BPR02 {remittance.payment_amount} != claim payments {paid_total} "
            f"- provider adjustments {plb_total}"
        )
