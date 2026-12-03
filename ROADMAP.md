# Roadmap

## Phase 1: core engine (done)

- X12 837P and 835 parsing with envelope validation and three-level 835 balancing
- HL7 v2 ADT parsing and FHIR R4 mapping (Patient, Claim, ClaimResponse)
- Reconciliation, CARC-based denial routing and a de-identified work queue
- RBAC, AES-256-GCM field encryption, HMAC pseudonymization and a hash-chained audit log
- LLM denial assistant seam with an enforced PHI guard and offline default client
- CLI, synthetic samples and offline tests

## Phase 2: service and dashboard

- **FastAPI service:**
  - Ingest endpoints for X12 and HL7 files.
  - Work queue list, assign and transition endpoints.
  - FHIR export endpoint.
  - OpenAPI spec published from the app.
- **Auth:** JWT bearer tokens whose role claim maps onto the existing `security.rbac` permissions.
- **PostgreSQL** through SQLAlchemy:
  - PHI columns stored as AES-GCM tokens, rows keyed by pseudonym.
  - Indexes on payer, status, priority and days outstanding for queue queries.
- **React and TypeScript dashboard:**
  - Work queue filtered by priority, category and payer, with lifecycle actions.
  - De-identified by default. A biller's "reveal claim" is an audited PHI read.
- **Hosted LLM clients** (Anthropic Claude, Azure OpenAI) behind `LLMClient`, with `PhiGuard` unchanged in front of them.

## Phase 3: Azure, infrastructure as code, operations

- **Terraform provisions:**
  - Resource group, Azure Container Registry, and Container Apps for the API and UI.
  - Azure Database for PostgreSQL Flexible Server with private networking.
  - Key Vault holding the encryption and pseudonymization keys, read through managed identity.
  - Log Analytics plus Application Insights, with OpenTelemetry traces and metrics from the API.
  - A storage account with an immutable blob container for anchoring the audit log head hash.
- **Alert rules:** ingest failures, 835 balancing errors and work queue items nearing timely filing.
- **GitHub Actions:**
  - CI on every PR.
  - `terraform plan` on PRs and `apply` on main.
  - Deployment through OIDC federated credentials, so no cloud secrets are stored in the repo.

## Phase 4: more transactions and integrations

- 270/271 eligibility before claim submission.
- 276/277 claim status to drive awaiting-remittance follow-up automatically.
- 999 and 277CA acknowledgment handling.
- SFTP ingestion through Azure Blob Storage SFTP.

## Out of scope

- Real PHI or production use.
- Any certification or compliance attestation.
