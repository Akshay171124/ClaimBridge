# Design decisions

Short records of the choices that shape this codebase and why they were made.

## 1. One normalized model between every format

837P, 835 and HL7 v2 each translate into `models.py` first. Reconciliation, the work queue and FHIR mapping only see that model. Adding a format (837I, a FHIR inbound feed) means writing one translator, not touching downstream logic. Translating between systems that model the same data differently is the core problem in revenue cycle integration. A single internal model keeps that translation in one place per format.

## 2. Delimiters come from the data, never from constants

X12 declares its delimiters in the fixed-width ISA, and HL7 v2 declares them in MSH-1 and MSH-2. Senders do use non-default delimiters, so both tokenizers read them from the message. A test runs the 837 sample with `|` as the element separator and newline as the terminator to prove it.

## 3. Money is Decimal

Amounts are `Decimal` from parse to reconciliation, and become JSON numbers only at the FHIR export boundary. The 835 balancing rules are exact equalities. Float rounding would produce false balancing failures.

## 4. Balancing is validation, not reporting

The 835 must balance at three levels: service line, claim, and transaction (BPR02 equals claim payments minus PLB). An imbalance means either the file or the parser is wrong. Either way the claim gets a discrepancy and lands in the work queue rather than being posted silently.

## 5. The work queue is de-identified

Work items hold payer, codes, procedure codes and amounts, and reference the claim by an HMAC pseudonym. Most queue work (prioritizing, assigning, tracking) needs no PHI, so the roles doing it never get PHI access. A biller resolves the pseudonym through an audited PHI read. A keyed HMAC is used rather than a plain hash: MRNs and account numbers come from a small, guessable space, and an unkeyed hash could be reversed by brute force.

## 6. Ciphertext is bound to its context

Each encrypted field uses `<patient_key>:<field>` as AES-GCM associated data. A ciphertext copied into another patient's record, or from `name` into `birth_date`, fails authentication instead of decrypting to the wrong person's data. Tokens carry a key id, so keys rotate without re-encrypting history.

## 7. The audit log is tamper-evident, with one known limit

Each entry hashes the previous one, so modifying or deleting a past entry breaks verification from that point on. A hash chain alone cannot detect someone deleting the newest entries, because the remaining chain is still valid. The fix is to anchor the latest hash somewhere the writer cannot rewrite. Phase 3 does this with an Azure immutable blob container.

Audit details are checked against a deny-list of PHI field names, and work-item notes are never copied into the audit log. A biller can type anything into a note, so only the fact that a note exists is recorded.

## 8. "No PHI to the model" is enforced by tests

Prompts are built from the de-identified work item. Before any prompt is sent, `PhiGuard` checks it against the PHI values of the underlying claim. It refuses on a match, using whole-token matching so a surname like Lee doesn't block the word "fleet". False positives fail safe: the prompt is withheld. The default `OfflineClient` needs no network or API key, so the full pipeline and its tests run anywhere.

## 9. Follow-up waits for the payment window

A claim with no remittance only becomes a work item after `follow_up_after_days` (default 30), unless it also has a discrepancy. Priority rises when a claim nears the timely-filing limit, because past that point the money is unrecoverable regardless of merit.

## 10. Deterministic FHIR resource ids

Resource ids are UUIDv5 values derived from the source identifiers. Re-running the same files produces the same ids, which keeps exports diffable and lets a downstream FHIR server treat a re-run as an update rather than a duplicate.
