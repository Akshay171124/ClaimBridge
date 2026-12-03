"""LLM-assisted denial explanations, with PHI kept out of every prompt.

The prompt is built only from the de-identified work item (payer, CARC/RARC
codes, procedure codes, amount, category). Before any prompt leaves the
process, PhiGuard checks it against the PHI values of the underlying claim
and refuses to send it if any appear. That makes "no PHI to the model" a
tested property instead of a convention.

LLMClient is a small seam: OfflineClient (deterministic, no network) is the
default so the pipeline and tests run without any API key. Hosted clients
(Anthropic Claude, Azure OpenAI) plug in behind the same interface in phase 2.
"""

from __future__ import annotations

import re
from typing import Protocol

from ..models import Claim
from ..recon.carc import describe
from ..worklist.queue import WorkItem


class PhiLeak(RuntimeError):
    pass


class LLMClient(Protocol):
    def complete(self, prompt: str) -> str: ...


def phi_values(claim: Claim) -> set[str]:
    values = {
        claim.patient_control_number,
        claim.medical_record_number,
        claim.subscriber.member_id,
        claim.subscriber.last_name,
        claim.subscriber.first_name,
        claim.patient.last_name,
        claim.patient.first_name,
    }
    for person in (claim.subscriber, claim.patient):
        if person.birth_date:
            values.add(person.birth_date.isoformat())
            values.add(person.birth_date.strftime("%Y%m%d"))
    return {v for v in values if v and len(v) >= 3}


class PhiGuard:
    def check(self, prompt: str, claim: Claim) -> None:
        # Whole-token match, so a surname like "Lee" doesn't trip on "fleet". False
        # positives fail safe: the prompt is withheld, never sent.
        found = sorted(
            v for v in phi_values(claim)
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(v)}(?![A-Za-z0-9])", prompt, re.IGNORECASE)
        )
        if found:
            raise PhiLeak(f"Prompt contains {len(found)} PHI value(s); refusing to send")


def build_prompt(item: WorkItem) -> str:
    reasons = "; ".join(
        f"{code}: {describe(code.split('-', 1)[1]).summary}" for code in item.codes
    ) or "none provided"
    return (
        "You are assisting a medical billing specialist. Explain this claim denial in two "
        "sentences and list the next three concrete steps.\n"
        f"Payer: {item.payer}\n"
        f"Denial reasons (CARC): {reasons}\n"
        f"Remark codes (RARC): {', '.join(item.remark_codes) or 'none'}\n"
        f"Procedure codes affected: {', '.join(item.procedure_codes) or 'whole claim'}\n"
        f"Amount at risk: ${item.amount_at_risk}\n"
        f"Category: {item.category}"
    )


class OfflineClient:
    """Deterministic stand-in for a hosted model, built from the CARC reference."""

    def complete(self, prompt: str) -> str:
        line = next((ln for ln in prompt.splitlines() if ln.startswith("Denial reasons")), "")
        return f"{line.removeprefix('Denial reasons (CARC): ')}. Next steps: see recommended action."


class DenialAssistant:
    def __init__(self, client: LLMClient | None = None, guard: PhiGuard | None = None):
        self._client = client or OfflineClient()
        self._guard = guard or PhiGuard()

    def explain(self, item: WorkItem, claim: Claim) -> str:
        prompt = build_prompt(item)
        self._guard.check(prompt, claim)
        return self._client.complete(prompt)
