"""X12 837P (005010X222A1) professional claim parser.

Loop map used here:
  2000A  HL*..*20   billing provider      (2010AA NM1*85)
  2000B  HL*..*22   subscriber            (SBR, 2010BA NM1*IL, 2010BB NM1*PR payer)
  2000C  HL*..*23   patient, if not self  (2010CA NM1*QC)
  2300   CLM        claim                 (REF*EA medical record number, HI diagnoses)
  2400   LX         service line          (SV1 procedure and charge, DTP*472 date)

The parser is a state machine over the flat segment list: HL segments set the
hierarchy level, CLM opens a claim under the current subscriber/patient, and
LX opens a service line under the current claim.
"""

from __future__ import annotations

from ..models import Claim, Organization, Person, ServiceLine
from .tokenizer import Transaction, X12Error, to_date, to_decimal

_DIAGNOSIS_QUALIFIERS = {"ABK", "ABF", "BK", "BF"}  # ICD-10 principal/other, ICD-9 legacy


def parse_837p(transaction: Transaction) -> list[Claim]:
    if transaction.set_id != "837":
        raise X12Error(f"Expected an 837 transaction, got {transaction.set_id}")

    claims: list[Claim] = []
    billing_provider = Organization(name="")
    subscriber: Person | None = None
    patient: Person | None = None
    payer = Organization(name="")
    last_person: Person | None = None
    claim: Claim | None = None
    line: ServiceLine | None = None
    line_number = 0

    for seg in transaction.segments:
        tag = seg.tag
        if tag == "HL":
            level = seg.get(3)
            if level == "22":
                subscriber, patient, payer = None, None, Organization(name="")
            elif level == "23":
                patient = None
            claim, line, last_person = None, None, None
        elif tag == "NM1":
            entity = seg.get(1)
            last_person = None
            if entity == "85":
                billing_provider = Organization(name=seg.get(3), identifier=seg.get(9))
            elif entity == "IL":
                subscriber = Person(
                    last_name=seg.get(3), first_name=seg.get(4), member_id=seg.get(9)
                )
                last_person = subscriber
            elif entity == "QC":
                patient = Person(last_name=seg.get(3), first_name=seg.get(4))
                last_person = patient
            elif entity == "PR":
                payer = Organization(name=seg.get(3), identifier=seg.get(9))
        elif tag == "DMG" and last_person is not None:
            last_person.birth_date = to_date(seg.get(2))
            last_person.sex = seg.get(3)
        elif tag == "CLM":
            if subscriber is None:
                raise X12Error(f"Claim {seg.get(1)} appears before any subscriber loop")
            facility = seg.components(5)
            claim = Claim(
                patient_control_number=seg.get(1),
                total_charge=to_decimal(seg.get(2), "CLM02"),
                place_of_service=facility[0] if facility else "",
                frequency_code=facility[2] if len(facility) > 2 else "",
                subscriber=subscriber,
                # Patient loop 2000C exists only when the patient is not the subscriber.
                patient=patient or subscriber,
                billing_provider=billing_provider,
                payer=payer,
            )
            claims.append(claim)
            line = None
        elif claim is None:
            continue
        elif tag == "REF" and line is None and seg.get(1) == "EA":
            claim.medical_record_number = seg.get(2)
        elif tag == "HI":
            for index in range(1, 13):
                parts = seg.components(index)
                if len(parts) >= 2 and parts[0] in _DIAGNOSIS_QUALIFIERS:
                    claim.diagnosis_codes.append(parts[1])
        elif tag == "LX":
            line_number = int(seg.get(1) or len(claim.lines) + 1)
            line = None
        elif tag == "SV1":
            procedure = seg.components(1)  # HC:99213:mod1:mod2...
            line = ServiceLine(
                line_number=line_number,
                procedure_code=procedure[1] if len(procedure) > 1 else "",
                modifiers=[m for m in procedure[2:] if m],
                charge=to_decimal(seg.get(2), "SV102"),
                units=to_decimal(seg.get(4) or "1", "SV104"),
            )
            claim.lines.append(line)
        elif tag == "DTP" and seg.get(1) == "472" and line is not None:
            line.service_date = to_date(seg.get(3))

    for c in claims:
        _validate(c)
    return claims


def _validate(claim: Claim) -> None:
    line_total = sum((line.charge for line in claim.lines), start=to_decimal("0"))
    if line_total != claim.total_charge:
        claim.issues.append(
            f"CLM02 total {claim.total_charge} does not equal service line sum {line_total}"
        )
    if not claim.lines:
        claim.issues.append("Claim has no service lines")
    if not claim.diagnosis_codes:
        claim.issues.append("Claim has no diagnosis codes")
