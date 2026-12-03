"""Map the normalized model to FHIR R4 resources (plain dicts, JSON-ready).

  RegisteredPatient / X12 Person  ->  Patient
  837P Claim                       ->  Claim
  835 RemitClaim                   ->  ClaimResponse

Required R4 elements are always populated (Claim: status, type, use, patient,
created, provider, priority, insurance; ClaimResponse: status, type, use,
patient, created, insurer, outcome). check_required() enforces that so a
mapping change can't silently drop one.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from ..models import Claim, Person, RegisteredPatient, RemitClaim, Remittance

NAMESPACE = uuid.UUID("6f1c2a52-4c1e-4e2b-9a8e-3d1b7f0c5a11")
ICD10_SYSTEM = "http://hl7.org/fhir/sid/icd-10-cm"
CPT_SYSTEM = "http://www.ama-assn.org/go/cpt"
CARC_SYSTEM = "https://x12.org/codes/claim-adjustment-reason-codes"
RARC_SYSTEM = "https://x12.org/codes/remittance-advice-remark-codes"
NPI_SYSTEM = "http://hl7.org/fhir/sid/us-npi"
CLAIM_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/claim-type"
ADJUDICATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/adjudication"
IDENTIFIER_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v2-0203"

_GENDER = {"F": "female", "M": "male", "U": "unknown", "O": "other"}

REQUIRED = {
    "Patient": [],
    "Claim": ["status", "type", "use", "patient", "created", "provider", "priority", "insurance"],
    "ClaimResponse": ["status", "type", "use", "patient", "created", "insurer", "outcome"],
}


def resource_id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{kind}:{key}"))


def icd10_with_dot(code: str) -> str:
    """X12 carries ICD-10-CM without the dot (J069); FHIR uses J06.9."""
    code = code.replace(".", "").upper()
    return code if len(code) <= 3 else f"{code[:3]}.{code[3:]}"


def money(amount: Decimal) -> dict:
    """Amounts stay Decimal internally and become JSON numbers only at this boundary."""
    return {"value": float(amount.quantize(Decimal("0.01"))), "currency": "USD"}


def _date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _drop_empty(resource: dict) -> dict:
    return {k: v for k, v in resource.items() if v not in (None, "", [], {})}


def patient_from_registration(p: RegisteredPatient) -> dict:
    identifiers = [
        {
            "type": {"coding": [{"system": IDENTIFIER_TYPE_SYSTEM, "code": "MR"}]},
            "value": p.mrn,
        }
    ]
    if p.member_id:
        identifiers.append(
            {
                "type": {"coding": [{"system": IDENTIFIER_TYPE_SYSTEM, "code": "MB"}]},
                "value": p.member_id,
            }
        )
    given = [n for n in (p.first_name, p.middle_name) if n]
    address = _drop_empty(
        {
            "line": [p.address.street] if p.address.street else [],
            "city": p.address.city,
            "state": p.address.state,
            "postalCode": p.address.postal_code,
        }
    )
    return _drop_empty(
        {
            "resourceType": "Patient",
            "id": resource_id("Patient", p.mrn),
            "identifier": identifiers,
            "name": [{"family": p.last_name, "given": given}],
            "gender": _GENDER.get(p.sex, "unknown"),
            "birthDate": _date(p.birth_date),
            "address": [address] if address else [],
            "telecom": [{"system": "phone", "value": p.phone}] if p.phone else [],
        }
    )


def patient_from_x12(person: Person, mrn: str) -> dict:
    """Fallback when no ADT registration exists for the claim's MRN."""
    key = mrn or person.member_id
    identifiers = []
    if mrn:
        identifiers.append(
            {"type": {"coding": [{"system": IDENTIFIER_TYPE_SYSTEM, "code": "MR"}]}, "value": mrn}
        )
    if person.member_id:
        identifiers.append(
            {
                "type": {"coding": [{"system": IDENTIFIER_TYPE_SYSTEM, "code": "MB"}]},
                "value": person.member_id,
            }
        )
    return _drop_empty(
        {
            "resourceType": "Patient",
            "id": resource_id("Patient", key),
            "identifier": identifiers,
            "name": [{"family": person.last_name, "given": [person.first_name]}],
            "gender": _GENDER.get(person.sex, "unknown"),
            "birthDate": _date(person.birth_date),
        }
    )


def claim_resource(claim: Claim, patient_ref: str, created: datetime | None = None) -> dict:
    created = created or datetime.now(timezone.utc)
    diagnosis = [
        {
            "sequence": i,
            "diagnosisCodeableConcept": {
                "coding": [{"system": ICD10_SYSTEM, "code": icd10_with_dot(code)}]
            },
        }
        for i, code in enumerate(claim.diagnosis_codes, start=1)
    ]
    items = []
    for line in claim.lines:
        service = {"coding": [{"system": CPT_SYSTEM, "code": line.procedure_code}]}
        item = {
            "sequence": line.line_number,
            "productOrService": service,
            "servicedDate": _date(line.service_date),
            "quantity": {"value": float(line.units)},
            "net": money(line.charge),
        }
        if line.modifiers:
            item["modifier"] = [{"coding": [{"system": CPT_SYSTEM, "code": m}]} for m in line.modifiers]
        items.append(_drop_empty(item))
    return _drop_empty(
        {
            "resourceType": "Claim",
            "id": resource_id("Claim", claim.patient_control_number),
            "identifier": [{"value": claim.patient_control_number}],
            "status": "active",
            "type": {"coding": [{"system": CLAIM_TYPE_SYSTEM, "code": "professional"}]},
            "use": "claim",
            "patient": {"reference": patient_ref},
            "created": created.isoformat(),
            "provider": {
                "identifier": {"system": NPI_SYSTEM, "value": claim.billing_provider.identifier},
                "display": claim.billing_provider.name,
            },
            "priority": {"coding": [{"code": "normal"}]},
            "insurance": [
                {
                    "sequence": 1,
                    "focal": True,
                    "coverage": {"display": f"{claim.payer.name} member {claim.subscriber.member_id}"},
                }
            ],
            "diagnosis": diagnosis,
            "item": items,
            "total": money(claim.total_charge),
        }
    )


def _outcome(remit: RemitClaim) -> str:
    if remit.status_code == "4":
        return "error"  # R4 has no "denied" outcome; the payer rejected payment
    if remit.issues:
        return "partial"
    return "complete"


def _adjudication(charge: Decimal, paid: Decimal, adjustments) -> list[dict]:
    result = [
        {"category": {"coding": [{"system": ADJUDICATION_SYSTEM, "code": "submitted"}]}, "amount": money(charge)},
        {"category": {"coding": [{"system": ADJUDICATION_SYSTEM, "code": "benefit"}]}, "amount": money(paid)},
    ]
    for adj in adjustments:
        result.append(
            {
                "category": {"coding": [{"code": adj.group, "display": f"X12 CAS group {adj.group}"}]},
                "reason": {"coding": [{"system": CARC_SYSTEM, "code": adj.reason}]},
                "amount": money(adj.amount),
            }
        )
    return result


def claim_response_resource(
    remit: RemitClaim, remittance: Remittance, patient_ref: str, claim_ref: str | None
) -> dict:
    items = []
    notes: list[dict] = []
    for seq, line in enumerate(remit.lines, start=1):
        item = {"itemSequence": seq, "adjudication": _adjudication(line.charge, line.paid, line.adjustments)}
        numbers = []
        for code in line.remark_codes:
            notes.append({"number": len(notes) + 1, "text": f"RARC {code}"})
            numbers.append(len(notes))
        if numbers:
            item["noteNumber"] = numbers
        items.append(item)
    return _drop_empty(
        {
            "resourceType": "ClaimResponse",
            "id": resource_id("ClaimResponse", f"{remit.patient_control_number}:{remit.payer_claim_control_number}"),
            "identifier": [{"value": remit.payer_claim_control_number}],
            "status": "active",
            "type": {"coding": [{"system": CLAIM_TYPE_SYSTEM, "code": "professional"}]},
            "use": "claim",
            "patient": {"reference": patient_ref},
            "created": (remittance.payment_date or date.today()).isoformat(),
            "insurer": {"display": remittance.payer.name},
            "request": {"reference": claim_ref} if claim_ref else None,
            "outcome": _outcome(remit),
            "disposition": f"X12 CLP02 status {remit.status_code}",
            "item": items,
            "adjudication": _adjudication(remit.total_charge, remit.paid, remit.adjustments)
            if remit.adjustments
            else [],
            "payment": {
                "amount": money(remit.paid),
                "date": _date(remittance.payment_date),
                "identifier": {"value": remittance.trace_number},
            },
            "processNote": notes,
        }
    )


def check_required(resource: dict) -> list[str]:
    kind = resource.get("resourceType", "")
    return [f"{kind}.{name} is missing" for name in REQUIRED.get(kind, []) if name not in resource]


def bundle(resources: list[dict]) -> dict:
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {"fullUrl": f"urn:uuid:{r['id']}", "resource": r} for r in resources
        ],
    }
