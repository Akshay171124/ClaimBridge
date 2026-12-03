"""Claim Adjustment Reason Code (CARC) reference used for denial routing.

Descriptions are short paraphrases for display, not the official X12 code
text. The official lists are maintained by X12 and change several times a
year, so production use would load them from the published code list rather
than from this curated subset.

CAS group codes (5010): CO contractual obligation (provider cannot bill the
patient), PR patient responsibility, OA other adjustment, PI payer-initiated
reduction.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReasonInfo:
    summary: str
    category: str
    action: str


CATEGORY_ACTIONS = {
    "patient_responsibility": "Transfer the balance to the patient statement.",
    "contractual": "Expected contractual write-down; post the adjustment.",
    "missing_info": "Correct the missing or invalid data and resubmit as a replacement claim.",
    "coding": "Review procedure, diagnosis and modifier coding; correct and resubmit or appeal.",
    "authorization": "Check for an authorization on file; request retro authorization or appeal with it.",
    "medical_necessity": "Appeal with clinical documentation supporting medical necessity.",
    "eligibility": "Verify coverage (270/271) and bill the correct payer or plan.",
    "timely_filing": "Appeal with proof of timely submission, otherwise write off.",
    "duplicate": "Confirm the original claim's status (276/277); usually no rework needed.",
    "noncovered": "Check for a signed patient waiver; bill the patient only if one exists.",
    "other": "Manual review required.",
}

CARC = {
    "1": ReasonInfo("Deductible", "patient_responsibility", ""),
    "2": ReasonInfo("Coinsurance", "patient_responsibility", ""),
    "3": ReasonInfo("Copayment", "patient_responsibility", ""),
    "4": ReasonInfo("Procedure code inconsistent with modifier, or modifier missing", "coding", ""),
    "11": ReasonInfo("Diagnosis inconsistent with procedure", "coding", ""),
    "16": ReasonInfo("Claim lacks information or has billing errors", "missing_info", ""),
    "18": ReasonInfo("Exact duplicate claim or service", "duplicate", ""),
    "22": ReasonInfo("May be covered by another payer (coordination of benefits)", "eligibility", ""),
    "27": ReasonInfo("Expenses incurred after coverage terminated", "eligibility", ""),
    "29": ReasonInfo("Time limit for filing has expired", "timely_filing", ""),
    "45": ReasonInfo("Charge exceeds fee schedule or contracted amount", "contractual", ""),
    "50": ReasonInfo("Not deemed medically necessary by the payer", "medical_necessity", ""),
    "96": ReasonInfo("Non-covered charge", "noncovered", ""),
    "97": ReasonInfo("Included in payment for another service already adjudicated", "coding", ""),
    "109": ReasonInfo("Not covered by this payer; send to the correct payer", "eligibility", ""),
    "197": ReasonInfo("Precertification or authorization absent", "authorization", ""),
    "204": ReasonInfo("Not covered under the patient's current benefit plan", "noncovered", ""),
    "253": ReasonInfo("Sequestration reduction in federal payment", "contractual", ""),
}

NON_DENIAL_CATEGORIES = {"patient_responsibility", "contractual"}


def describe(reason: str) -> ReasonInfo:
    info = CARC.get(reason)
    if info is None:
        return ReasonInfo(f"CARC {reason} (not in local reference)", "other", CATEGORY_ACTIONS["other"])
    return ReasonInfo(info.summary, info.category, CATEGORY_ACTIONS[info.category])


def is_denial(group: str, reason: str) -> bool:
    """PR is never a denial; CO/OA/PI count unless the reason is contractual."""
    if group == "PR":
        return False
    return describe(reason).category not in NON_DENIAL_CATEGORIES
