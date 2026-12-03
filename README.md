# ClaimBridge

A healthcare claims and remittance integration engine. ClaimBridge ingests X12 837P claims, X12 835 remittances and HL7 v2 ADT registrations. It normalizes them into one model and maps them to FHIR R4. It then reconciles what was billed against what was paid and routes denials into a de-identified work queue with recommended next actions. The pipeline runs behind role-based access control, field-level encryption and a tamper-evident audit log.

All data in this repository is synthetic. No real patients, payers or bank accounts are represented.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q

claimbridge run --claims samples/837p_sample.x12 --remit samples/835_sample.x12 \
  --adt samples/adt_registrations.hl7 --out out --as-of 2026-12-03
claimbridge verify-audit out/audit.jsonl
```

Expected summary:

```
Claims: 4  Remittances: 1  Registrations: 2
Billed $845  Paid $255  Denied $370
  AWAITING_REMITTANCE     1
  DENIED                  1
  PAID                    1
  PARTIAL_DENIAL          1
Work queue: HIGH 1, MEDIUM 1, LOW 1
```

Try `--role integration` (can ingest, cannot export PHI) or `--role viewer` (cannot ingest) to see access control and the audit trail in action.

## Pipeline

```mermaid
flowchart LR
    A[X12 837P claims] --> T[Tokenizer and envelope validation]
    B[X12 835 remittance] --> T
    C[HL7 v2 ADT] --> H[HL7 parser]
    T --> N[Normalized model]
    H --> N
    N --> R[Reconciliation]
    N --> F[FHIR R4: Patient, Claim, ClaimResponse]
    R --> Q[De-identified work queue]
    Q --> L[Denial assistant behind PHI guard]
    N --> E[Encrypted patient store]
```

| Module | What it does |
|---|---|
| `x12/tokenizer.py` | Reads delimiters from the fixed-width ISA. Validates ISA/IEA, GS/GE and ST/SE control numbers and segment counts. |
| `x12/claim837.py` | 837P state machine over the HL hierarchy: billing provider, subscriber, optional dependent patient, claims and service lines. |
| `x12/remit835.py` | 835 payment, claim and service-line adjudication, CAS adjustments, RARC remarks and PLB provider adjustments. Runs the line, claim and transaction balancing checks. |
| `hl7/parser.py` | HL7 v2 with MSH-declared delimiters, repetitions, components and escape sequences. Maps PID to a patient record. |
| `fhir/mapper.py` | Patient, Claim and ClaimResponse resources, with ICD-10 dot normalization and a required-element check on every resource. |
| `recon/engine.py` | Matches CLP01 to CLM01. Classifies each claim as paid, partially denied, denied, patient responsibility, reversed, awaiting remittance or unmatched, and lists any discrepancies. |
| `recon/carc.py` | CARC reference that maps denial reasons to categories and recommended actions. |
| `worklist/queue.py` | Work items keyed by pseudonymous IDs. Enforces a lifecycle state machine, assigns priority from amount and timely-filing risk, and audits every change. |
| `security/` | RBAC, AES-256-GCM field encryption with key rotation, HMAC pseudonymization and a hash-chained audit log. |
| `assistant/denial.py` | Builds LLM prompts from de-identified fields only. A PHI guard refuses to send any prompt containing a patient identifier. |

## Safeguards

These map to the technical safeguards in the HIPAA Security Rule (45 CFR 164.312). This is a design reference, not a compliance claim. HIPAA compliance also depends on administrative and physical safeguards, risk analysis and business associate agreements, none of which software alone provides.

| Safeguard | Implementation |
|---|---|
| Access control, 164.312(a) | Role-based permissions with least privilege. The work queue is de-identified, so queue-only roles never need PHI access. |
| Encryption, 164.312(a)(2)(iv) | AES-256-GCM per field. The patient key and field name are bound as associated data, so a ciphertext can't be replayed into another record. |
| Audit controls, 164.312(b) | Every PHI export, ingest and denied attempt is logged. Entries carry no PHI values, and free-text notes are excluded. |
| Integrity, 164.312(c) | SHA-256 hash chain over audit entries, plus X12 envelope and balancing validation on every inbound file. |
| Minimum necessary | LLM prompts carry codes and amounts only. The guard enforces this with tests rather than by convention. |

## Design notes

See [docs/design-decisions.md](docs/design-decisions.md) for the reasoning behind the main choices. See [docs/x12-primer.md](docs/x12-primer.md) for a reference on the transactions involved.

## Limitations

- The 837P and 835 parsers cover the loops this engine uses, not every situational segment in the implementation guides.
- The CARC reference is a curated subset with paraphrased descriptions. Production use would load the published X12 code lists.
- Storage is in memory with JSON outputs. PostgreSQL, the API and the UI are on the [roadmap](ROADMAP.md).

## Roadmap

[ROADMAP.md](ROADMAP.md) covers the FastAPI service, React/TypeScript work queue, Azure deployment with Terraform, and the remaining transactions (270/271, 276/277, 999/277CA).
