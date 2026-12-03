"""End-to-end pipeline: ingest -> normalize -> reconcile -> work queue -> export.

Ingest needs the INGEST permission. The work queue output is de-identified.
FHIR and reconciliation exports carry PHI, so they need READ_PHI and every
export is audited.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone

from . import fhir
from .hl7 import parse_messages, patient_from_pid
from .models import Claim, Person, RegisteredPatient, Remittance
from .recon import ReconResult, reconcile
from .security import AuditLog, FieldCipher, Permission, Pseudonymizer, User, authorize
from .worklist import WorkItem, WorkQueue
from .x12 import parse_835, parse_837p, parse_interchange


@dataclass
class PipelineOutput:
    as_of: date
    claims: list[Claim]
    remittances: list[Remittance]
    patients: dict[str, RegisteredPatient]
    results: list[ReconResult]
    queue: WorkQueue
    work_items: list[WorkItem]
    encrypted_patients: list[dict] = field(default_factory=list)

    def claim_for_key(self, pseudo: Pseudonymizer, claim_key: str) -> Claim | None:
        return next(
            (c for c in self.claims if pseudo.key_for("clm", c.patient_control_number) == claim_key),
            None,
        )


def run(
    claim_files: list[str],
    remit_files: list[str],
    adt_files: list[str],
    user: User,
    *,
    cipher: FieldCipher,
    pseudo: Pseudonymizer,
    audit: AuditLog,
    as_of: date,
    timely_filing_days: int = 90,
    follow_up_after_days: int = 30,
) -> PipelineOutput:
    authorize(user, Permission.INGEST, audit, "ingest")

    claims: list[Claim] = []
    for text in claim_files:
        for transaction in parse_interchange(text).transactions("837"):
            claims.extend(parse_837p(transaction))

    remittances: list[Remittance] = []
    for text in remit_files:
        for transaction in parse_interchange(text).transactions("835"):
            remittances.append(parse_835(transaction))

    patients: dict[str, RegisteredPatient] = {}
    for text in adt_files:
        for message in parse_messages(text):
            if message.message_type.startswith("ADT"):
                patient = patient_from_pid(message)
                patients[patient.mrn] = patient

    audit.record(
        user.id, user.role, "ingest.complete", "ingest",
        detail={
            "claims": len(claims),
            "remittances": len(remittances),
            "remitted_claims": sum(len(r.claims) for r in remittances),
            "registrations": len(patients),
        },
    )

    results = reconcile(claims, remittances, as_of)
    queue = WorkQueue(audit, pseudo, timely_filing_days, follow_up_after_days)
    items = queue.build(user, results)

    output = PipelineOutput(
        as_of=as_of,
        claims=claims,
        remittances=remittances,
        patients=patients,
        results=results,
        queue=queue,
        work_items=items,
    )
    output.encrypted_patients = _encrypt_patients(output, cipher, pseudo)
    return output


def _encrypt_patients(output: PipelineOutput, cipher: FieldCipher, pseudo: Pseudonymizer) -> list[dict]:
    """PHI at rest: one record per patient, every identifying field encrypted.

    The associated data binds each ciphertext to its patient and field.
    """
    records: dict[str, dict] = {}

    def add(mrn: str, values: dict[str, str]) -> None:
        key = pseudo.key_for("pat", mrn)
        if key in records:
            return
        records[key] = {
            "patient_key": key,
            "fields": {
                name: cipher.encrypt(value, context=f"{key}:{name}")
                for name, value in values.items()
                if value
            },
        }

    for mrn, p in output.patients.items():
        add(mrn, {
            "mrn": mrn,
            "name": f"{p.last_name}, {p.first_name}",
            "birth_date": p.birth_date.isoformat() if p.birth_date else "",
            "member_id": p.member_id,
            "address": f"{p.address.street}, {p.address.city}, {p.address.state} {p.address.postal_code}",
            "phone": p.phone,
        })
    for claim in output.claims:
        person = claim.patient
        mrn = claim.medical_record_number or person.member_id
        add(mrn, {
            "mrn": claim.medical_record_number,
            "name": f"{person.last_name}, {person.first_name}",
            "birth_date": person.birth_date.isoformat() if person.birth_date else "",
            "member_id": claim.subscriber.member_id,
        })
    return list(records.values())


def _patient_resource(output: PipelineOutput, person: Person | None, mrn: str) -> dict:
    if mrn and mrn in output.patients:
        return fhir.patient_from_registration(output.patients[mrn])
    return fhir.patient_from_x12(person or Person(last_name="UNKNOWN", first_name=""), mrn)


def export_fhir(output: PipelineOutput, user: User, audit: AuditLog) -> dict:
    authorize(user, Permission.READ_PHI, audit, "export:fhir")
    created = datetime.combine(output.as_of, time(), tzinfo=timezone.utc)
    resources: dict[str, dict] = {}
    claim_refs: dict[str, str] = {}

    for claim in output.claims:
        patient = _patient_resource(output, claim.patient, claim.medical_record_number)
        resources[patient["id"]] = patient
        resource = fhir.claim_resource(claim, f"urn:uuid:{patient['id']}", created)
        resources[resource["id"]] = resource
        claim_refs[claim.patient_control_number] = f"urn:uuid:{resource['id']}"

    by_pcn = {c.patient_control_number: c for c in output.claims}
    for remittance in output.remittances:
        for remit in remittance.claims:
            claim = by_pcn.get(remit.patient_control_number)
            if claim:
                patient = _patient_resource(output, claim.patient, claim.medical_record_number)
            else:
                patient = _patient_resource(output, remit.patient, "")
            resources[patient["id"]] = patient
            response = fhir.claim_response_resource(
                remit, remittance, f"urn:uuid:{patient['id']}", claim_refs.get(remit.patient_control_number)
            )
            resources[response["id"]] = response

    problems = [p for r in resources.values() for p in fhir.check_required(r)]
    if problems:
        raise ValueError("FHIR mapping produced invalid resources: " + "; ".join(problems))
    return fhir.bundle(list(resources.values()))


def export_reconciliation(output: PipelineOutput, user: User, audit: AuditLog) -> list[dict]:
    authorize(user, Permission.READ_PHI, audit, "export:reconciliation")
    return [
        {
            "patient_control_number": r.patient_control_number,
            "status": r.status.value,
            "payer": r.payer,
            "billed": str(r.billed),
            "paid": str(r.paid),
            "patient_responsibility": str(r.patient_responsibility),
            "contractual": str(r.contractual),
            "denied": str(r.denied),
            "denial_codes": r.denial_codes,
            "remark_codes": r.remark_codes,
            "discrepancies": r.discrepancies,
            "days_outstanding": r.days_outstanding,
        }
        for r in output.results
    ]
