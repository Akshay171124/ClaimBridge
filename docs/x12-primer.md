# X12 and HL7 primer

A working reference for the transactions ClaimBridge handles or plans to handle. These are summaries in plain language. The authoritative source is the X12 5010 implementation guides (TR3s), which HIPAA has mandated for these transactions since 2012.

## Envelopes and delimiters

```
ISA ... interchange (one file, one sender to one receiver)
  GS ... functional group (one kind of transaction: HC = claims, HP = remittance)
    ST ... transaction set (one 837 or 835)
    SE ... segment count and ST02 echo
  GE ... transaction count and GS06 echo
IEA ... group count and ISA13 echo
```

- The ISA is fixed-width at 106 characters, including the terminator. Character 4 is the element separator, ISA11 the repetition separator (5010), ISA16 the component separator, and the next character the segment terminator.
- ISA15 is `T` for test and `P` for production.
- Acknowledgments:
  - TA1 acknowledges the interchange envelope.
  - The 999 reports syntax acceptance or rejection per transaction. It replaced the 997 in 5010.
  - The 277CA reports business-level acceptance or rejection of each claim at the clearinghouse or payer front door.

## 837 claims

- 837P (professional) is the electronic CMS-1500. 837I (institutional) is the UB-04, and 837D covers dental.
- 837P hierarchy:
  - 2000A `HL*n**20` billing provider (2010AA `NM1*85` with NPI)
  - 2000B `HL*n*p*22` subscriber (`SBR`, 2010BA `NM1*IL` member, 2010BB `NM1*PR` payer)
  - 2000C `HL*n*p*23` patient, present only when the patient is not the subscriber (`SBR02` other than 18)
  - 2300 `CLM` claim:
    - CLM01 is the patient control number.
    - CLM02 is the total charge.
    - CLM05 is a composite of place of service, qualifier and frequency code. Frequency 1 means original, 7 replacement and 8 void.
    - `HI` carries diagnoses (ABK principal ICD-10, ABF other) without the decimal point.
  - 2400 `LX` service line (`SV1` procedure, charge, units, diagnosis pointers; `DTP*472` date of service)
- CLM02 must equal the sum of the SV102 line charges.

## 835 remittance

- `BPR` says how much was paid and how. BPR02 is the amount and BPR16 the date. BPR01 `I` means remittance information only, with the money moving separately by ACH.
- `TRN02` is the check or EFT trace number. It is how a payment deposited in the bank gets matched back to its 835 (reassociation).
- 2100 `CLP` claim payment:
  - CLP01 echoes the 837 CLM01, and is the primary match key.
  - CLP02 is the status: 1 processed as primary, 2 secondary, 4 denied, 22 reversal.
  - CLP03 is the charge, CLP04 the paid amount and CLP05 the patient responsibility.
  - CLP07 is the payer's own claim control number.
- 2110 `SVC` service line payment: SVC02 charge, SVC03 paid.
- `CAS` adjustments: a group code, then up to six reason/amount/quantity triplets.
  - CO, contractual obligation: the provider absorbs it and cannot bill the patient (CO-45 is the routine fee-schedule write-down).
  - PR, patient responsibility: deductible (1), coinsurance (2) and copay (3) go to the patient statement.
  - OA, other adjustment, and PI, payer-initiated reduction.
- CARC (claim adjustment reason code) says why money was adjusted. RARC (remittance advice remark code, in `LQ*HE`) adds detail, for example M62 for a missing authorization number.
- `PLB` provider-level adjustments are not tied to a claim, such as WO for overpayment recovery or L6 for interest. Positive amounts reduce the payment.
- Balancing:
  - Service line: SVC02 minus SVC03 equals the line's CAS total.
  - Claim: CLP03 minus CLP04 equals all claim-level and line-level CAS.
  - Transaction: BPR02 equals the sum of CLP04 minus the PLB total.

## Eligibility and claim status (roadmap)

- 270/271: eligibility inquiry and response. Is the member covered on this date, and what are the copay, deductible and coinsurance?
- 276/277: claim status inquiry and response. The 277 `STC` segment carries a status category, for example A1 received, A2 accepted into adjudication, A3 returned as unprocessable, P1 pending, F1 finalized and paid, F2 finalized and denied.

## HL7 v2 and FHIR

- HL7 v2 is pipe-delimited, event-driven messaging, still the backbone of most EHR interfaces.
  - ADT events include A01 admit, A03 discharge, A04 register outpatient and A08 update patient information.
  - MSH-1 and MSH-2 declare the delimiters, so MSH field numbering is offset by one.
  - PID carries demographics: PID-3 identifiers, PID-5 name, PID-7 birth date, PID-8 sex, PID-11 address.
- FHIR R4 is resource-based JSON over REST. Claim, ClaimResponse, ExplanationOfBenefit, Coverage and Patient cover the financial side.
- CMS interoperability rules push payers toward FHIR APIs, but X12 remains the HIPAA-mandated format for claims and remittance.

## Questions worth being able to answer

- **How do you match an 835 to an 837?** Match CLP01 to CLM01 for the claim, then SVC procedure and date to the 837 lines. The payer's CLP07 identifies its own record for follow-up, and TRN02 ties the remittance to the bank deposit.
- **How do you know an 835 is correct?** It must balance at line, claim and transaction level. An imbalance means the file or the parser is wrong, so it should never be posted silently.
- **CO-45 versus CO-197?** CO-45 is an expected contractual write-down. CO-197 is a denial for missing authorization, and the money may be recoverable with a retro authorization or appeal.
- **Why de-identify the work queue?** Minimum necessary: most queue work needs codes and amounts, not identities, so fewer roles need PHI access and fewer PHI reads need auditing.
- **What does a 999 tell you that a 277CA doesn't?** A 999 says the file was syntactically valid. A 277CA says whether each claim was accepted for processing. A file can pass the 999 while individual claims are rejected on the 277CA.
