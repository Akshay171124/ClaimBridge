"""Normalized domain model.

Every inbound format (X12 837P, X12 835, HL7 v2) is translated into these
types first. Reconciliation, the work queue and the FHIR mapper only ever see
this model, never raw segments, so adding a new inbound format means writing
one translator rather than touching downstream logic.

Money is always Decimal. Floats are never used for amounts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class Person:
    last_name: str
    first_name: str
    member_id: str = ""
    birth_date: date | None = None
    sex: str = ""  # X12 DMG03 / HL7 PID-8 code: F, M, U


@dataclass
class Organization:
    name: str
    identifier: str = ""  # NPI for providers, payer ID for payers


@dataclass
class ServiceLine:
    line_number: int
    procedure_code: str
    modifiers: list[str] = field(default_factory=list)
    charge: Decimal = Decimal("0")
    units: Decimal = Decimal("1")
    service_date: date | None = None


@dataclass
class Claim:
    """A professional claim from an X12 837P (loop 2300 and its 2400 lines)."""

    patient_control_number: str  # CLM01, the provider's own claim/account id
    total_charge: Decimal
    place_of_service: str
    frequency_code: str
    subscriber: Person
    patient: Person
    billing_provider: Organization
    payer: Organization
    medical_record_number: str = ""  # REF*EA in loop 2300
    diagnosis_codes: list[str] = field(default_factory=list)  # ICD-10-CM, no dot
    lines: list[ServiceLine] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def first_service_date(self) -> date | None:
        dates = [line.service_date for line in self.lines if line.service_date]
        return min(dates) if dates else None


@dataclass
class Adjustment:
    """One CAS reason/amount pair. group is CO, PR, OA or PI (5010 group codes)."""

    group: str
    reason: str  # CARC code
    amount: Decimal
    quantity: Decimal | None = None

    @property
    def code(self) -> str:
        return f"{self.group}-{self.reason}"


@dataclass
class RemitLine:
    procedure_code: str
    modifiers: list[str] = field(default_factory=list)
    charge: Decimal = Decimal("0")
    paid: Decimal = Decimal("0")
    units: Decimal = Decimal("1")
    service_date: date | None = None
    adjustments: list[Adjustment] = field(default_factory=list)
    remark_codes: list[str] = field(default_factory=list)  # RARC from LQ*HE


@dataclass
class RemitClaim:
    """Payer adjudication of one claim from an X12 835 (loop 2100)."""

    patient_control_number: str  # CLP01, echoes the 837 CLM01
    status_code: str  # CLP02
    total_charge: Decimal  # CLP03
    paid: Decimal  # CLP04
    patient_responsibility: Decimal  # CLP05
    payer_claim_control_number: str = ""  # CLP07
    patient: Person | None = None
    statement_start: date | None = None
    adjustments: list[Adjustment] = field(default_factory=list)  # claim-level CAS
    lines: list[RemitLine] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def all_adjustments(self) -> list[Adjustment]:
        result = list(self.adjustments)
        for line in self.lines:
            result.extend(line.adjustments)
        return result

    def remark_codes(self) -> list[str]:
        return [code for line in self.lines for code in line.remark_codes]


@dataclass
class ProviderAdjustment:
    """PLB provider-level adjustment (not tied to a single claim)."""

    reason: str
    reference: str
    amount: Decimal


@dataclass
class Remittance:
    payer: Organization
    payee: Organization
    payment_amount: Decimal  # BPR02
    payment_date: date | None  # BPR16
    trace_number: str  # TRN02, the check or EFT number
    claims: list[RemitClaim] = field(default_factory=list)
    provider_adjustments: list[ProviderAdjustment] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


@dataclass
class Address:
    street: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""


@dataclass
class RegisteredPatient:
    """Patient demographics from an HL7 v2 ADT message (PID segment)."""

    mrn: str
    last_name: str
    first_name: str
    middle_name: str = ""
    birth_date: date | None = None
    sex: str = ""
    address: Address = field(default_factory=Address)
    phone: str = ""
    member_id: str = ""
